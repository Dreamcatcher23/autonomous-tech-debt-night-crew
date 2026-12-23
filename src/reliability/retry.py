from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar


T = TypeVar("T")


class RetryExhaustedError(RuntimeError):
    """Raised when all configured retry attempts fail."""

    def __init__(self, attempts: int, last_error: BaseException) -> None:
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(
            f"Operation failed after {attempts} attempts: {last_error}"
        )


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 30.0
    multiplier: float = 2.0
    jitter: float = 0.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")

        if self.base_delay < 0:
            raise ValueError("base_delay cannot be negative.")

        if self.max_delay < 0:
            raise ValueError("max_delay cannot be negative.")

        if self.max_delay < self.base_delay:
            raise ValueError(
                "max_delay must be greater than or equal to base_delay."
            )

        if self.multiplier < 1:
            raise ValueError("multiplier must be at least 1.")

        if not 0 <= self.jitter <= 1:
            raise ValueError("jitter must be between 0 and 1.")

    def delay_for_retry(
        self,
        retry_number: int,
        *,
        random_fn: Callable[[float, float], float] | None = None,
    ) -> float:
        if retry_number < 1:
            raise ValueError("retry_number must be at least 1.")

        delay = self.base_delay * (
            self.multiplier ** (retry_number - 1)
        )
        delay = min(delay, self.max_delay)

        if self.jitter > 0 and delay > 0:
            generator = random_fn or random.uniform
            delay += generator(0.0, delay * self.jitter)
            delay = min(delay, self.max_delay)

        return max(0.0, delay)


def retry_call(
    operation: Callable[[], T],
    policy: RetryPolicy | None = None,
    *,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    retry_if: Callable[[BaseException], bool] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, float, BaseException], None] | None = None,
) -> T:
    """Run an operation with bounded exponential backoff retries."""

    active_policy = policy or RetryPolicy()
    attempt = 1

    while True:
        try:
            return operation()
        except BaseException as exc:
            if not isinstance(exc, retry_on):
                raise

            if retry_if is not None and not retry_if(exc):
                raise

            if attempt >= active_policy.max_attempts:
                raise RetryExhaustedError(attempt, exc) from exc

            delay = active_policy.delay_for_retry(attempt)

            if on_retry is not None:
                on_retry(attempt, delay, exc)

            sleep_fn(delay)
            attempt += 1
