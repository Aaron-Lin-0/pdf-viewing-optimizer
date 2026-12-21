"""Deterministic coverage of completion-driven Bitmap scheduling."""

import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import patch

import bitmap_render
from pdf_runtime import TimeBudgetExceeded


def groups(indices):
    return iter((None, None, None, [(index,)]) for index in indices)


def page(index, size=1):
    return SimpleNamespace(index=index, encoded=b'x' * size)


class Pool:
    def __init__(self):
        self.futures = []

    def submit(self, fn, *args):
        future = Future()
        self.futures.append(future)
        return future


class CompletionSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.budget = SimpleNamespace(seconds=None)
        self.stats = {}

    def run_schedule(self, indices, wait, workers=2):
        with patch.object(bitmap_render, 'wait', side_effect=wait):
            return list(bitmap_render._schedule(self.pool, groups(indices), workers,
                                                self.budget, self.stats))

    def test_refills_before_first_group_completes_and_yields_in_order(self):
        calls = 0

        def complete(pending, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.assertEqual(len(self.pool.futures), 2)
                chosen = self.pool.futures[1]
                chosen.set_result([page(1)])
            else:
                self.assertEqual(len(self.pool.futures), 3)
                self.assertFalse(self.pool.futures[0].done())
                chosen = self.pool.futures[0]
                chosen.set_result([page(0)])
                self.pool.futures[2].set_result([page(2)])
            return {chosen}, set(pending) - {chosen}

        # Return already finished futures on the final wait.
        def wait(pending, **kwargs):
            done = {future for future in pending if future.done()}
            return (done, set(pending) - done) if done else complete(pending, **kwargs)

        result = self.run_schedule(range(3), wait)
        self.assertEqual([p.index for p in result], [0, 1, 2])
        self.assertGreaterEqual(self.stats['out_of_order_groups'], 1)

    def test_byte_threshold_throttles_then_resumes_after_ordered_flush(self):
        calls = 0

        def wait(pending, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.assertEqual(len(self.pool.futures), 2)
                chosen, result = self.pool.futures[1], page(1, 4)
            elif calls == 2:
                self.assertEqual(len(self.pool.futures), 2)
                chosen, result = self.pool.futures[0], page(0)
            else:
                self.assertEqual(len(self.pool.futures), 3)
                chosen, result = self.pool.futures[2], page(2)
            chosen.set_result([result])
            return {chosen}, set(pending) - {chosen}

        with patch.object(bitmap_render, 'REORDER_BYTES', 4):
            result = self.run_schedule(range(3), wait)
        self.assertEqual([p.index for p in result], [0, 1, 2])
        self.assertGreaterEqual(self.stats['peak_waiting_bytes'], 4)

    def test_invalid_group_and_result_order_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'group order'):
            self.run_schedule([1], lambda *args, **kwargs: self.fail('unexpected wait'))

        def wait(pending, **kwargs):
            future = self.pool.futures[0]
            future.set_result([page(1)])
            return {future}, set()

        with self.assertRaisesRegex(ValueError, 'out-of-order'):
            self.run_schedule([0], wait)

    def test_worker_exception_propagates(self):
        def wait(pending, **kwargs):
            future = self.pool.futures[0]
            future.set_exception(RuntimeError('worker failed'))
            return {future}, set()

        with self.assertRaisesRegex(RuntimeError, 'worker failed'):
            self.run_schedule([0], wait)

    def test_timeout_is_reported(self):
        self.budget = SimpleNamespace(seconds=10, timeout=lambda seconds: 0.25)

        def wait(pending, **kwargs):
            self.assertEqual(kwargs['timeout'], 0.25)
            return set(), set(pending)

        with self.assertRaises(TimeBudgetExceeded):
            self.run_schedule([0], wait)


if __name__ == '__main__':
    unittest.main()
