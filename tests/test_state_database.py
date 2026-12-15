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

import json
import tempfile
import unittest
from uuid import UUID

from sqlalchemy import select
from structlog.testing import capture_logs

from lsst.daf.butler import Butler, CollectionType
from lsst.prompt_publication_service.configs.prompt_processing_outputs import (
    PROMPT_PROCESSING_OUTPUT_CONFIG,
)
from lsst.prompt_publication_service.register import register_dataset_batch_file
from lsst.prompt_publication_service.register_daytime_ap import register_daytime_ap_output
from lsst.prompt_publication_service.schema import (
    Dataset,
    DatasetLocationStatus,
    DayObs,
    DaytimeApStatus,
    DimensionRecordStatus,
    PublishableDataset,
    UnknownDataset,
    Visit,
    VisitPublicationStatus,
)
from lsst.prompt_publication_service.test_utils import (
    DAY_OBS,
    EXPOSURE1,
    EXPOSURE2,
    EXPOSURE_DATASET_TYPE,
    NONVISIT_DATASET_TYPE,
    UNPUBLISHED_VISIT_DATASET_TYPE,
    VISIT1,
    VISIT2,
    VISIT_DATASET_TYPE,
    create_empty_butler_repo,
    create_publication_state_db,
    load_base_dimension_data,
    load_visit_dimension_data,
    register_test_dataset_types,
)


class TestRegistration(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        repo = self.enterContext(create_empty_butler_repo())
        self.butler: Butler = self.enterContext(Butler.from_config(repo, run="run"))
        load_base_dimension_data(self.butler)
        load_visit_dimension_data(self.butler)
        register_test_dataset_types(self.butler)

    async def asyncSetUp(self) -> None:
        self.db = await self.enterAsyncContext(create_publication_state_db())

    async def test_register_datasets(self) -> None:
        pvi1 = self.butler.put(10, VISIT_DATASET_TYPE, instrument="LSSTCam", visit=VISIT1.id, detector=10)
        pvi2 = self.butler.put(11, VISIT_DATASET_TYPE, instrument="LSSTCam", visit=VISIT2.id, detector=11)
        rti = self.butler.put(
            2, NONVISIT_DATASET_TYPE, instrument="LSSTCam", detector=10, group="2025-12-03T07:58:25.583"
        )
        exposure_dataset1 = self.butler.put(
            10, EXPOSURE_DATASET_TYPE, instrument="LSSTCam", exposure=EXPOSURE1.id, detector=10
        )
        exposure_dataset2 = self.butler.put(
            11, EXPOSURE_DATASET_TYPE, instrument="LSSTCam", exposure=EXPOSURE2.id, detector=10
        )

        batch_data = {
            "batch_id": "59643df0-e0ed-445c-9fbe-417b526eab6b",
            "datasets": [
                *(str(ref.id) for ref in [pvi1, pvi2, rti, exposure_dataset1, exposure_dataset2]),
                # An arbitrary dataset ID that is not present in the Butler
                # database.
                "f3b0055f-7375-4154-b1e4-922656c0af44",
            ],
        }
        fh = self.enterContext(tempfile.NamedTemporaryFile("w", delete_on_close=False))
        fh.write(json.dumps(batch_data))
        fh.close()
        batch_file = fh.name

        async def register_datasets() -> None:
            with capture_logs() as logs:
                await register_dataset_batch_file(self.db, self.butler, batch_file)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["log_level"], "warning")
            self.assertIn("f3b0055f-7375-4154-b1e4-922656c0af44", logs[0]["missing_ids"])

        async def check_datasets() -> None:
            async with self.db.session() as session:
                datasets = list(await session.scalars(select(Dataset)))
                self.assertEqual(len(datasets), 5)
                visit_datasets = [d for d in datasets if d.dataset_type == VISIT_DATASET_TYPE]
                visit_datasets.sort(key=lambda d: d.visit or 0)
                nonvisit_datasets = [d for d in datasets if d.dataset_type == NONVISIT_DATASET_TYPE]
                exposure_datasets = [d for d in datasets if d.dataset_type == EXPOSURE_DATASET_TYPE]
                exposure_datasets.sort(key=lambda d: d.visit or 0)

            self.assertEqual(len(visit_datasets), 2)
            self.assertEqual(visit_datasets[0].id, pvi1.id)
            self.assertEqual(visit_datasets[0].dataset_type, "difference_image")
            self.assertEqual(visit_datasets[0].instrument, "LSSTCam")
            self.assertEqual(visit_datasets[0].visit, VISIT1.id)
            self.assertEqual(visit_datasets[0].butler_data_id, {"detector": 10})
            self.assertIs(visit_datasets[0].embargo_status, DatasetLocationStatus.PRESENT)
            self.assertIs(visit_datasets[0].prompt_prep_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(visit_datasets[0].repo_main_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(visit_datasets[0].google_int_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(visit_datasets[0].google_prod_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIsNone(visit_datasets[0].unembargo_time)

            self.assertEqual(visit_datasets[1].id, pvi2.id)
            self.assertEqual(visit_datasets[1].dataset_type, "difference_image")
            self.assertEqual(visit_datasets[1].instrument, "LSSTCam")
            self.assertEqual(visit_datasets[1].visit, VISIT2.id)
            self.assertEqual(visit_datasets[1].butler_data_id, {"detector": 11})
            self.assertIs(visit_datasets[1].embargo_status, DatasetLocationStatus.PRESENT)
            self.assertIs(visit_datasets[1].prompt_prep_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(visit_datasets[1].repo_main_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(visit_datasets[1].google_int_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(visit_datasets[1].google_prod_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIsNone(visit_datasets[1].unembargo_time)

            self.assertEqual(len(nonvisit_datasets), 1)
            self.assertEqual(nonvisit_datasets[0].id, rti.id)
            self.assertEqual(nonvisit_datasets[0].dataset_type, NONVISIT_DATASET_TYPE)
            self.assertEqual(nonvisit_datasets[0].instrument, "LSSTCam")
            self.assertEqual(
                nonvisit_datasets[0].visit,
                2025120200440,  # looked up via group -> exposure -> visit
            )
            self.assertEqual(
                nonvisit_datasets[0].butler_data_id, {"detector": 10, "group": "2025-12-03T07:58:25.583"}
            )
            self.assertIs(nonvisit_datasets[0].embargo_status, DatasetLocationStatus.PRESENT)
            self.assertIs(nonvisit_datasets[0].prompt_prep_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(nonvisit_datasets[0].repo_main_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(nonvisit_datasets[0].google_int_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(nonvisit_datasets[0].google_prod_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIsNone(nonvisit_datasets[0].unembargo_time)

            self.assertEqual(len(exposure_datasets), 2)
            self.assertEqual(exposure_datasets[0].id, exposure_dataset1.id)
            self.assertEqual(exposure_datasets[0].dataset_type, EXPOSURE_DATASET_TYPE)
            self.assertEqual(exposure_datasets[0].instrument, "LSSTCam")
            self.assertEqual(exposure_datasets[0].visit, EXPOSURE1.id)
            self.assertEqual(exposure_datasets[0].butler_data_id, {"detector": 10, "exposure": 2025120200439})
            self.assertIs(exposure_datasets[0].embargo_status, DatasetLocationStatus.PRESENT)
            self.assertIs(exposure_datasets[0].prompt_prep_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(exposure_datasets[0].repo_main_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(exposure_datasets[0].google_int_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(exposure_datasets[0].google_prod_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIsNone(exposure_datasets[0].unembargo_time)

            self.assertEqual(exposure_datasets[1].id, exposure_dataset2.id)
            self.assertEqual(exposure_datasets[1].dataset_type, EXPOSURE_DATASET_TYPE)
            self.assertEqual(exposure_datasets[1].instrument, "LSSTCam")
            self.assertEqual(exposure_datasets[1].visit, EXPOSURE2.id)
            self.assertEqual(exposure_datasets[1].butler_data_id, {"detector": 10, "exposure": 2025120200440})
            self.assertIs(exposure_datasets[1].embargo_status, DatasetLocationStatus.PRESENT)
            self.assertIs(exposure_datasets[1].prompt_prep_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(exposure_datasets[1].repo_main_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(exposure_datasets[1].google_int_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(exposure_datasets[1].google_prod_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIsNone(exposure_datasets[1].unembargo_time)

            async with self.db.session() as session:
                unknowns = list(await session.scalars(select(UnknownDataset)))
            self.assertEqual(len(unknowns), 1)
            self.assertEqual(unknowns[0].id, UUID("f3b0055f-7375-4154-b1e4-922656c0af44"))
            self.assertIn(batch_data["batch_id"], unknowns[0].error)

            async with self.db.session() as session:
                dayobs_rows = list(await session.scalars(select(DayObs)))
            self.assertEqual(len(dayobs_rows), 1)
            self.assertEqual(dayobs_rows[0].id, DAY_OBS)
            self.assertEqual(dayobs_rows[0].daytime_ap_status, DaytimeApStatus.INCOMPLETE)

        await register_datasets()
        await check_datasets()

        async with self.db.session() as session:
            visits = list(await session.scalars(select(Visit)))
            visits.sort(key=lambda visit: visit.id)

        def _assert_initial_dimension_status_values(row: Visit) -> None:
            self.assertIs(row.embargo_status, DimensionRecordStatus.INITIAL)
            self.assertIs(row.prompt_prep_status, DimensionRecordStatus.NEVER_PRESENT)
            self.assertIs(row.repo_main_status, DimensionRecordStatus.NEVER_PRESENT)
            self.assertIs(row.google_int_status, VisitPublicationStatus.NEVER_PRESENT)
            self.assertIs(row.google_prod_status, VisitPublicationStatus.NEVER_PRESENT)

        self.assertEqual(len(visits), 2)

        self.assertEqual(visits[0].id, VISIT1.id)
        self.assertEqual(visits[0].instrument, "LSSTCam")
        self.assertEqual(visits[0].day_obs, DAY_OBS)
        self.assertEqual(visits[0].time, VISIT1.time)
        _assert_initial_dimension_status_values(visits[0])

        self.assertEqual(visits[1].id, VISIT2.id)
        self.assertEqual(visits[1].instrument, "LSSTCam")
        self.assertEqual(visits[0].day_obs, DAY_OBS)
        self.assertEqual(visits[1].time, VISIT2.time)
        _assert_initial_dimension_status_values(visits[1])

        # Dataset registration is idempotent.
        await register_datasets()
        await check_datasets()
        # If any state has changed, re-registering a dataset should not change
        # it.
        async with self.db.session() as session:
            dataset = await session.scalar(select(Dataset).where(Dataset.id == pvi1.id))
            assert dataset is not None
            dataset.prompt_prep_status = DatasetLocationStatus.PRESENT

            day_obs = await session.scalar(select(DayObs).where(DayObs.id == DAY_OBS))
            assert day_obs is not None
            day_obs.daytime_ap_status = DaytimeApStatus.COMPLETED
            await session.commit()
        await register_datasets()
        async with self.db.session() as session:
            dataset = await session.scalar(select(Dataset).where(Dataset.id == pvi1.id))
            assert dataset is not None
            self.assertEqual(dataset.prompt_prep_status, DatasetLocationStatus.PRESENT)
            day_obs = await session.scalar(select(DayObs).where(DayObs.id == DAY_OBS))
            assert day_obs is not None
            self.assertEqual(day_obs.daytime_ap_status, DaytimeApStatus.COMPLETED)

    async def test_register_daytime_ap_outputs(self) -> None:
        self.butler.collections.register("run1")
        self.butler.collections.register("run2")
        pvi1 = self.butler.put(
            10, VISIT_DATASET_TYPE, instrument="LSSTCam", visit=VISIT1.id, detector=10, run="run1"
        )
        pvi2 = self.butler.put(
            11, VISIT_DATASET_TYPE, instrument="LSSTCam", visit=VISIT2.id, detector=11, run="run1"
        )
        unpublished = self.butler.put(
            10, UNPUBLISHED_VISIT_DATASET_TYPE, instrument="LSSTCam", visit=VISIT1.id, detector=10, run="run1"
        )
        shadowed_pvi1 = self.butler.put(
            10, VISIT_DATASET_TYPE, instrument="LSSTCam", visit=VISIT1.id, detector=10, run="run2"
        )

        chained_collection = "daytimeAP"
        self.butler.collections.register(chained_collection, CollectionType.CHAINED)
        self.butler.collections.redefine_chain(chained_collection, ["run1", "run2"])

        await register_daytime_ap_output(
            self.db,
            self.butler,
            PROMPT_PROCESSING_OUTPUT_CONFIG,
            DAY_OBS,
            chained_collection,
        )

        # Verify day obs row was inserted.
        async with self.db.session() as session:
            day_obs = list(await session.scalars(select(DayObs)))
        self.assertEqual(len(day_obs), 1)
        self.assertEqual(day_obs[0].id, DAY_OBS)
        self.assertIs(day_obs[0].daytime_ap_status, DaytimeApStatus.COMPLETED)

        # Verify dataset rows were inserted.
        async with self.db.session() as session:
            datasets = list(await session.scalars(select(Dataset)))
        self.assertCountEqual(
            [dataset.id for dataset in datasets],
            [pvi1.id, pvi2.id, shadowed_pvi1.id, unpublished.id],
        )
        for dataset in datasets:
            self.assertEqual(dataset.instrument, "LSSTCam")
            self.assertIs(dataset.embargo_status, DatasetLocationStatus.PRESENT)
            self.assertIs(dataset.prompt_prep_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(dataset.google_int_status, DatasetLocationStatus.NEVER_PRESENT)
            self.assertIs(dataset.google_prod_status, DatasetLocationStatus.NEVER_PRESENT)
        ds = {dataset.id: dataset for dataset in datasets}
        self.assertEqual(ds[pvi1.id].visit, VISIT1.id)
        self.assertEqual(ds[pvi1.id].butler_data_id, {"detector": 10})
        self.assertEqual(ds[pvi1.id].dataset_type, VISIT_DATASET_TYPE)
        self.assertEqual(ds[pvi2.id].visit, VISIT2.id)
        self.assertEqual(ds[pvi2.id].butler_data_id, {"detector": 11})
        self.assertEqual(ds[pvi2.id].dataset_type, VISIT_DATASET_TYPE)
        self.assertEqual(ds[shadowed_pvi1.id].visit, VISIT1.id)
        self.assertEqual(ds[shadowed_pvi1.id].butler_data_id, {"detector": 10})
        self.assertEqual(ds[shadowed_pvi1.id].dataset_type, VISIT_DATASET_TYPE)
        self.assertEqual(ds[unpublished.id].visit, VISIT1.id)
        self.assertEqual(ds[unpublished.id].butler_data_id, {"detector": 10})
        self.assertEqual(ds[unpublished.id].dataset_type, UNPUBLISHED_VISIT_DATASET_TYPE)

        # Verify visit rows were inserted.
        async with self.db.session() as session:
            visits = list(await session.scalars(select(Visit)))
        self.assertCountEqual([visit.id for visit in visits], [VISIT1.id, VISIT2.id])
        for visit in visits:
            self.assertEqual(visit.instrument, "LSSTCam")
            self.assertEqual(visit.day_obs, DAY_OBS)
            self.assertIs(visit.embargo_status, DimensionRecordStatus.INITIAL)
        visits_by_id = {visit.id: visit for visit in visits}
        self.assertEqual(visits_by_id[VISIT1.id].time, VISIT1.time)
        self.assertEqual(visits_by_id[VISIT2.id].time, VISIT2.time)

        # Verify that only the two "find-first" datasets from the front of the
        # chain end up in the publishable_dataset table.
        async with self.db.session() as session:
            publishable = list(await session.scalars(select(PublishableDataset)))
        self.assertCountEqual(
            [row.dataset_id for row in publishable],
            [pvi1.id, pvi2.id],
        )
        for row in publishable:
            self.assertEqual(row.day_obs, DAY_OBS)

        # Overwrite the list of datasets to be published by registering the
        # same day_obs a second time with a different collection.
        await register_daytime_ap_output(
            self.db,
            self.butler,
            PROMPT_PROCESSING_OUTPUT_CONFIG,
            DAY_OBS,
            "run2",
        )
        async with self.db.session() as session:
            revised_publishable = list(await session.scalars(select(PublishableDataset)))
        self.assertEqual(len(revised_publishable), 1)
        self.assertEqual(revised_publishable[0].dataset_id, shadowed_pvi1.id)
