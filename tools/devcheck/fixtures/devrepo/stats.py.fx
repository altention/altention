def average(nums):
    """Mean of a list of numbers."""
    return sum(nums) // len(nums)


def spread(nums):
    """Largest minus smallest."""
    return max(nums) - min(nums)
