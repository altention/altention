import unittest

import cart
import prices
import report


class Prices(unittest.TestCase):
    def test_whole(self):
        self.assertEqual(prices.to_cents(5), 500)


class Cart(unittest.TestCase):
    def test_total_single(self):
        self.assertEqual(cart.total_cents([(19.99, 1)]), 1998)

    def test_total_many(self):
        self.assertEqual(cart.total_cents([(2.50, 2), (1.00, 1)]), 600)

    def test_discount(self):
        self.assertEqual(cart.discounted(1000, 10), 900)


class Report(unittest.TestCase):
    def test_line(self):
        self.assertEqual(report.line("pen", 0.29, 1), "pen x1  $0.29")


if __name__ == "__main__":
    unittest.main()
