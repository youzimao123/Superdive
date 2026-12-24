import os
import threading
import time
import unittest

from superdive.desktop import SingleInstance


@unittest.skipUnless(os.name == "nt", "Windows single-instance guard")
class SingleInstanceTests(unittest.TestCase):
    def test_second_instance_signals_first_and_does_not_own_mutex(self):
        suffix = "%d-%d" % (os.getpid(), time.time_ns())
        names = dict(mutex_name=r"Local\SuperdiveTestMutex-" + suffix,
                     event_name=r"Local\SuperdiveTestEvent-" + suffix)
        first = SingleInstance(**names)
        second = SingleInstance(**names)
        fired = threading.Event()
        try:
            self.assertTrue(first.acquire())
            first.start_summon_watcher(fired.set)
            self.assertFalse(second.acquire())
            self.assertTrue(fired.wait(2.0), "second launch did not signal the first instance")
        finally:
            second.close()
            first.close()

    def test_reacquire_after_release(self):
        suffix = "%d-%d" % (os.getpid(), time.time_ns())
        names = dict(mutex_name=r"Local\SuperdiveTestMutex-" + suffix,
                     event_name=r"Local\SuperdiveTestEvent-" + suffix)
        first = SingleInstance(**names)
        self.assertTrue(first.acquire())
        first.close()
        second = SingleInstance(**names)
        try:
            self.assertTrue(second.acquire())
        finally:
            second.close()


if __name__ == "__main__":
    unittest.main()
