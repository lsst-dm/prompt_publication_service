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

from dataclasses import dataclass
from typing import Awaitable, Literal, Protocol

from lsst.daf.butler import LabeledButlerFactory

from ..config import DatasetTypeConfiguration
from ..database import Database
from .impl.process_pool import WorkerPool


@dataclass(frozen=True)
class TaskContext:
    """Task dependencies provided by the top-level task runner that do not
    depend on the individual task configuration.
    """

    dataset_config: DatasetTypeConfiguration
    butler_factory: LabeledButlerFactory
    state_database: Database
    worker_pool: WorkerPool


@dataclass(frozen=True)
class TaskRunResult[_T]:
    result: Literal["success", "no-work-found"]
    data: _T
    """Task-specific information for debugging and unit tests -- not used by
    main task runner.
    """


class Task[_T](Protocol):
    def get_name(self) -> str:
        """Return a human-readable name identifying this task instance, for
        use in logs and error messages.
        """
        ...

    def run(self, ctx: TaskContext) -> Awaitable[TaskRunResult[_T]]: ...
