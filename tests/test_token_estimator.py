from blender_agent.llm.token_estimator import TokenEstimator


def test_empty_text():
    estimator = TokenEstimator()
    assert estimator.count("") == 0


def test_nonempty_text():
    estimator = TokenEstimator()
    assert estimator.count("Create a wheel") > 0


def test_longer_prompt():
    estimator = TokenEstimator()

    short = estimator.count("Create a wheel")
    long = estimator.count(
        "Create a realistic motorcycle wheel "
        "with spokes, brake discs and a rubber tyre"
    )

    assert long > short


def test_safety_margin():
    estimator = TokenEstimator(
        safety_margin=0.20,
        overhead=100
    )

    text = "Create a motorcycle wheel"

    assert estimator.estimate(text) == 105


def test_deterministic():
    estimator = TokenEstimator()
    text = "Create a motorcycle wheel"

    assert estimator.count(text) == estimator.count(text)