# This file is part of prompt_publication_service.
#
# Developed for the LSST Data Management System.
# This product includes software developed by the LSST Project
# (https://www.lsst.org).
# See the COPYRIGHT file at the top-level directory of this distribution
# for details of code ownership.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import backoff
from sqlalchemy import Select, and_, select
from sqlalchemy.exc import OperationalError

from lsst.daf.butler import DataCoordinate, DatasetId
from lsst.daf.butler._rubin.transfer_datasets_in_place import transfer_datasets_in_place

from ..config import DatasetTypeConfiguration
from ..logging import get_global_logger
from ..schema import (
    ButlerRepository,
    Dataset,
    DatasetLocationStatus,
    DayObs,
    DaytimeApStatus,
    PublishableDataset,
    Visit,
    VisitPublicationStatus,
)
from .base import Task, TaskContext, TaskRunResult
from .impl.dataset_transfer_tracker import DatasetTransferTracker

_LOG = get_global_logger()

OUTPUT_TAGGED_COLLECTION = "Prompt/Available/Outputs"


class PublishTask(Task):
    """Task for publishing visits from prompt_prep to the end-user Google repositories.

    For each visit, the dimension records and associated datasets are
    transferred to the target repository as a single atomic unit.
    No files are transferred -- only the Butler Postgres database is modified.
    """

    _MAX_CONCURRENCY = 16
    _MAX_VISITS_PER_QUERY = 1000

    def __init__(self, *, source_repository: ButlerRepository, target_repository: ButlerRepository) -> None:
        self._source_repository = source_repository
        self._target_repository = target_repository
        self._log = _LOG.bind(
            task="publish visits",
            source_repository=source_repository,
            target_repository=target_repository,
        )
        self._concurrency_semaphore = asyncio.BoundedSemaphore(self._MAX_CONCURRENCY)

    def get_name(self) -> str:
        return f"PublishTask({self._source_repository} -> {self._target_repository})"

    async def run(self, ctx: TaskContext) -> TaskRunResult[list[int]]:
        visits = await self._find_visits_to_publish(ctx)
        visit_ids = [visit.id for visit in visits]
        self._log.info("visits found", count=len(visits))
        if len(visits) == 0:
            return TaskRunResult("no-work-found", data=[])

        async with asyncio.TaskGroup() as tg:
            for visit in visits:
                tg.create_task(self._publish_visit(ctx, visit))
        self._log.info("completed publishing visits", count=len(visits))
        return TaskRunResult("success", data=visit_ids)

    async def _find_visits_to_publish(self, ctx: TaskContext) -> list[Visit]:
        """Finds the visits are ready to be published to Google."""

        query = (
            select(Visit)
            .join(DayObs)
            .where(
                # Find visits that haven't been published yet...
                Visit.get_publication_status_column(self._target_repository)
                == VisitPublicationStatus.NEVER_PRESENT,
                # ... that occurred on a day_obs where Daytime AP has
                # completed...
                DayObs.daytime_ap_status == DaytimeApStatus.COMPLETED,
                # ... where all publishable datasets have been successfully
                # unembargoed.
                ~(
                    self._generate_publishable_dataset_query(ctx.dataset_config, Visit)
                    .where(
                        Dataset.get_status_column(self._source_repository) != DatasetLocationStatus.PRESENT,
                    )
                    .exists()
                ),
            )
            .limit(self._MAX_VISITS_PER_QUERY)
        )
        async with ctx.state_database.session() as session:
            visits = list(await session.scalars(query))
            session.expunge_all()
            return visits

    def _generate_publishable_dataset_query(
        self, config: DatasetTypeConfiguration, visit: Visit | type[Visit]
    ) -> Select[Dataset]:
        """Return a SQLAlchemy query that selects rows from the dataset table
        that are candidates for publication as part of the given visit.  This
        includes datasets that should eventually be published but are not
        currently ready for publication -- that is, there is no constraint on
        the presence of the dataset in prompt_prep.

        Parameters
        ----------
        config
            DatasetTypeConfiguration identifying which dataset types are
            included in publication.
        visit
            The visit we will be searching for datasets -- either as a single
            row, or as a table object from a parent query.
        """
        publishable_dataset_types = config.filter(lambda item: item.publish_to_public).dataset_types()
        return (
            select(Dataset)
            .join(
                PublishableDataset,
                and_(
                    PublishableDataset.day_obs == visit.day_obs,
                    PublishableDataset.dataset_id == Dataset.id,
                ),
            )
            .where(
                Dataset.instrument == visit.instrument,
                Dataset.visit == visit.id,
                Dataset.dataset_type.in_(publishable_dataset_types),
            )
        )

    async def _publish_visit(self, ctx: TaskContext, visit: Visit) -> None:
        visit_id = visit.id
        async with self._concurrency_semaphore:
            self._log.info("start publish visit", visit_id=visit_id)
            datasets = await self._find_datasets_to_publish(ctx, visit)
            self._log.info("visit datasets found", visit_id=visit_id, count=len(datasets))
            result = await asyncio.to_thread(self._publish_visit_sync, ctx, visit, datasets)
            async with ctx.state_database.session() as session:
                session.add(visit)
                visit.set_publication_status_column(self._target_repository, result.status)
                await result.datasets.persist_transfer_result(session)
                await session.commit()
            self._log.info("done publish visit", visit_id=visit_id)

    @backoff.on_exception(backoff.expo, OperationalError, max_tries=5, max_time=60)
    def _publish_visit_sync(
        self, ctx: TaskContext, visit: Visit, datasets: list[DatasetId]
    ) -> _VisitPublishResult:
        with (
            ctx.butler_factory.create_butler(self._source_repository) as source_butler,
            ctx.butler_factory.create_butler(self._target_repository) as target_butler,
        ):
            tracker = DatasetTransferTracker(
                source_repository=self._source_repository, target_repository=self._target_repository
            )
            found_refs = tracker.find_datasets(source_butler, datasets)
            if tracker.get_missing_datasets():
                self._log.error(
                    "Visit publication failed due to missing datasets",
                    visit=visit.id,
                    missing_datasets=tracker.get_missing_datasets(),
                )
                return _VisitPublishResult(datasets=tracker, status=VisitPublicationStatus.INCOMPLETE)

            # Register any unknown dataset types outside the transaction,
            # because Butler doesn't allow dataset types to be registered
            # within an explicit transaction.
            dataset_types = {ref.datasetType for ref in found_refs}
            for dt in dataset_types:
                target_butler.registry.registerDatasetType(dt)

            # Make the entire publication process atomic.
            with target_butler.transaction():
                # Publish visit and visit-associated dimension records.
                data_coordinate = DataCoordinate.standardize(
                    {"instrument": visit.instrument, "visit": visit.id},
                    universe=source_butler.dimensions,
                )
                target_butler.transfer_dimension_records_from(source_butler, [data_coordinate])
                # Transfer the datasets associated with the visit.
                transfer_datasets_in_place(source_butler, target_butler, found_refs)
                target_butler.registry.associate(OUTPUT_TAGGED_COLLECTION, found_refs)
            tracker.mark_refs_completed(found_refs)
            return _VisitPublishResult(datasets=tracker, status=VisitPublicationStatus.PUBLISHED)

    async def _find_datasets_to_publish(self, ctx: TaskContext, visit: Visit) -> list[DatasetId]:
        query = (
            self._generate_publishable_dataset_query(ctx.dataset_config, visit)
            .where(
                Dataset.get_status_column(self._source_repository) == DatasetLocationStatus.PRESENT,
            )
            .with_only_columns(Dataset.id)
        )
        async with ctx.state_database.session() as session:
            return list(await session.scalars(query))


@dataclass
class _VisitPublishResult:
    datasets: DatasetTransferTracker
    status: VisitPublicationStatus


publish_to_google_task = PublishTask(
    source_repository="prompt_prep",
    target_repository="prompt_google_int",
)
