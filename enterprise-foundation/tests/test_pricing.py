from enterprise.pricing import cost_usd


def test_unpriced_model_is_zero_and_flagged():
    assert cost_usd("unknown:model", 1000, 1000, prices={}) == (0.0, False)


def test_priced_model_math():
    prices = {
        "m": {"input_per_mtok": 2.0, "output_per_mtok": 10.0}
    }  # test fixture numbers, not real prices
    assert cost_usd("m", 1_000_000, 500_000, prices) == (7.0, True)
