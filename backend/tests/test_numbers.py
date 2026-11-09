from decimal import Decimal

import pytest

from hisab.numbers import find_amounts, main_amount


@pytest.mark.parametrize("text,expected", [
    ("আজকে ২৫ হাজার টাকার সবজি বিক্রি করেছি", 25000),
    ("২৫০০০ টাকা", 25000),
    ("25k sale", 25000),
    ("২৫হাজার", 25000),
    ("1.5 lakh", 150000),
    ("দেড় লাখ টাকা", 150000),
    ("সাড়ে তিন হাজার", 3500),
    ("আড়াই হাজার টাকা", 2500),
    ("পৌনে দুই লাখ", 175000),
    ("সোয়া এক হাজার", 1250),
    ("২ লাখ ৫০ হাজার", 250000),
    ("এক হাজার পাঁচশো", 1500),
    ("পাঁচশো পঞ্চাশ টাকা", 550),
    ("দুই কোটি", 20000000),
    ("১২,৩৪,৫৬৭ টাকা", 1234567),
    ("rahim ke 20 hajar dilam", 20000),
    ("paid 1,200 tk electricity bill", 1200),
    ("পঁচিশ হাজার", 25000),
    ("five thousand", 5000),
    ("500.50 taka", Decimal("500.50")),
])
def test_main_amount(text, expected):
    assert main_amount(text) == Decimal(expected)


def test_ignores_phone_numbers_and_no_amount():
    assert main_amount("call 01712345678 tomorrow") is None
    assert main_amount("বিদ্যুৎ বিল দিলাম") is None


def test_multiple_amounts_in_order():
    vals = [a.value for a in find_amounts("৫০০ টাকা নগদ আর ১৫০০ বাকি")]
    assert vals == [Decimal(500), Decimal(1500)]
