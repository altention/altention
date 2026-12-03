import unittest

import stats


class Average(unittest.TestCase):
    def test_whole(self):
        self.assertEqual(stats.average([2, 4, 6]), 4)

    def test_fraction(self):
        self.assertEqual(stats.average([1, 2]), 1.5)


class Spread(unittest.TestCase):
    def test_spread(self):
        self.assertEqual(stats.spread([3, 9, 5]), 6)


if __name__ == "__main__":
    unittest.main()
