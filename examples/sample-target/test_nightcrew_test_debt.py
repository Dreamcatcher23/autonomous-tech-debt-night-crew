from nightcrew_test_debt import calculate_total


def test_calculate_total_sums_items():
    assert calculate_total([1, 2, 3]) == 6


def test_calculate_total_of_empty_list_is_zero():
    assert calculate_total([]) == 0
