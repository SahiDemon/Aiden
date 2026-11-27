"""'Speakers' is a Windows audio output, not a Spotify Connect device name."""
from src.media.spotify_utils import find_best_device

PC = {"name": "SAHIDEMONDESK", "type": "Computer", "is_active": False}
PHONE = {"name": "Galaxy S24", "type": "Smartphone", "is_active": False}


def test_speakers_fall_back_to_the_computer_device():
    assert find_best_device([PC], "speaker") is PC
    assert find_best_device([PHONE, PC], "speakers") is PC
    assert find_best_device([PC], "my headphones") is PC


def test_a_real_device_name_still_wins_over_the_output_fallback():
    kitchen = {"name": "Kitchen speaker", "type": "Speaker", "is_active": False}
    assert find_best_device([PC, kitchen], "kitchen speaker") is kitchen


def test_unknown_non_output_name_is_still_not_found():
    assert find_best_device([PC], "living room tv") is None


def test_no_computer_means_no_fallback_for_speakers():
    assert find_best_device([PHONE], "speakers") is None
