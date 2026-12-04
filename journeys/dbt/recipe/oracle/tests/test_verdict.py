from journeys.compare import Comparison
from journeys.verdict import journey_outcome, step_outcome

PASS = "passed"
WRONG = "wrong result"
STOP = "stopped"
NR = "not reached"


def test_exit_zero_no_key_is_passed():
    assert step_outcome(0, None) == PASS


def test_exit_zero_unequal_is_wrong_result():
    assert step_outcome(0, Comparison(equal=False, difference="x")) == WRONG


def test_exit_zero_equal_is_passed():
    assert step_outcome(0, Comparison(equal=True)) == PASS


def test_nonzero_exit_is_stopped():
    assert step_outcome(2, None) == STOP
    assert step_outcome(2, Comparison(equal=True)) == STOP


def test_wrong_result_does_not_stop():
    res = journey_outcome([PASS, WRONG, PASS])
    assert res.ending == "completed with wrong results"
    assert NR not in res.steps
    assert res.steps == [PASS, WRONG, PASS]


def test_completed_when_all_pass():
    res = journey_outcome([PASS, PASS, PASS])
    assert res.ending == "completed"


def test_stop_marks_later_not_reached():
    res = journey_outcome([PASS, STOP, None, None])
    assert res.ending == "stopped at step 2"
    assert res.steps == [PASS, STOP, NR, NR]


def test_connect_refused_is_stopped_at_step_1():
    res = journey_outcome([STOP, None, None])
    assert res.ending == "stopped at step 1"
    assert res.steps == [STOP, NR, NR]
