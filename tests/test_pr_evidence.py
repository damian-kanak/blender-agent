import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from pr_evidence import EvidenceError, is_modelling_experiment, verify_embedded_images


def test_modelling_branch_detection():
    assert is_modelling_experiment("experiment-18-live", {}) is True
    assert is_modelling_experiment("feature/foo", {"modelling_experiment": False}) is False
    assert is_modelling_experiment("feature/foo", {"modelling_experiment": True}) is True
    assert is_modelling_experiment("feature/foo", {}) is False


def test_embedded_images_require_pr_body_match():
    url = "https://raw.githubusercontent.com/acme/repo/abcdef1/docs/a.png"
    record = {"embedded_images": [{"url": url}]}
    verify_embedded_images(record, f"![x]({url})")
    with pytest.raises(EvidenceError, match="pr_description_missing_images"):
        verify_embedded_images(record, "no images here")
    with pytest.raises(EvidenceError, match="pr_description_missing_embedded_url"):
        verify_embedded_images(record, "![](https://raw.githubusercontent.com/acme/repo/abcdef1/docs/other.png)")