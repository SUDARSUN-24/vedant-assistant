"""Run blocking work in the Qt thread pool and deliver the outcome on the UI thread."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QThreadPool, Signal, Slot


class Task(QObject):
    """One background job.

    `fn` runs on a pool thread. `on_result(value)` or `on_error(exception)` is then called
    on the thread that created the Task (the UI thread), via a queued signal.
    """

    _done = Signal(object, object)  # (result, error)

    def __init__(
        self,
        fn: Callable[[], Any],
        on_result: Callable[[Any], None],
        on_error: Callable[[Exception], None],
        parent: QObject,
    ) -> None:
        super().__init__(parent)
        self._fn = fn
        self._on_result = on_result
        self._on_error = on_error
        self._done.connect(self._deliver)

    def start(self) -> None:
        QThreadPool.globalInstance().start(self._run)

    def _run(self) -> None:
        try:
            result, error = self._fn(), None
        except Exception as exc:  # noqa: BLE001 - every failure must reach the UI, not kill the thread
            result, error = None, exc
        self._done.emit(result, error)

    @Slot(object, object)
    def _deliver(self, result: Any, error: Exception | None) -> None:
        try:
            if error is not None:
                self._on_error(error)
            else:
                self._on_result(result)
        finally:
            self.deleteLater()


def run_async(
    parent: QObject,
    fn: Callable[[], Any],
    on_result: Callable[[Any], None],
    on_error: Callable[[Exception], None],
) -> Task:
    task = Task(fn, on_result, on_error, parent)
    task.start()
    return task
