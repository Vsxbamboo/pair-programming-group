"""MachineDriver 契约测试。负责人：C（机器维护）。所有时长按 conftest.JOB_MS（5 秒）计。"""
import pytest

from conftest import JOB_MS
from drink.model import DrinkError, ErrorCode, FaultCode, JobState

COMPONENT = "machine"
CUP = {"black_tea": 200, "milk": 150, "cup": 1}


@pytest.fixture
def m(system):
    return system.machine


def code_of(fn, *args):
    with pytest.raises(DrinkError) as e:
        fn(*args)
    return e.value.code


def test_initial_status(m):
    s = m.status()
    assert (s.machine_id, s.online, s.busy, s.faults) == ("M001", True, False, ())


def test_job_runs_to_done(m, clock):
    m.start_job("O1", CUP)
    assert m.status().busy
    j = m.job_status("O1")
    assert j.state == JobState.RUNNING and 0 <= j.progress < 100 and j.step
    clock.advance(JOB_MS)
    j = m.job_status("O1")
    assert (j.state, j.progress) == (JobState.DONE, 100)
    assert not m.status().busy


def test_not_done_one_ms_early(m, clock):
    m.start_job("O1", CUP)
    clock.advance(JOB_MS - 1)
    assert m.job_status("O1").state == JobState.RUNNING


def test_progress_never_decreases(m, clock):
    m.start_job("O1", CUP)
    seen = []
    for _ in range(6):
        seen.append(m.job_status("O1").progress)
        clock.advance(JOB_MS // 5)
    assert seen == sorted(seen) and seen[-1] == 100


def test_busy_rejects_second_job_but_same_id_is_idempotent(m, clock):
    m.start_job("O1", CUP)
    m.start_job("O1", CUP)
    assert code_of(m.start_job, "O2", CUP) == ErrorCode.MACHINE_UNAVAILABLE
    clock.advance(JOB_MS)
    m.start_job("O2", CUP)
    assert m.job_status("O2").state == JobState.RUNNING


def test_unknown_job(m):
    assert code_of(m.job_status, "nope") == ErrorCode.NOT_FOUND


def test_fault_during_job(m, clock):
    m.start_job("O1", CUP)
    clock.advance(1000)
    m.inject_fault(FaultCode.CUP_JAM)
    j = m.job_status("O1")
    assert (j.state, j.fault) == (JobState.FAILED, FaultCode.CUP_JAM)
    clock.advance(JOB_MS)
    assert m.job_status("O1").state == JobState.FAILED
    s = m.status()
    assert (s.online, s.busy, s.faults) == (False, False, (FaultCode.CUP_JAM,))
    assert code_of(m.start_job, "O2", CUP) == ErrorCode.MACHINE_UNAVAILABLE


def test_clear_faults(m):
    m.inject_fault(FaultCode.CUP_JAM)
    m.inject_fault(FaultCode.PUMP_ERROR)
    assert m.clear_fault(FaultCode.CUP_JAM).faults == (FaultCode.PUMP_ERROR,)
    s = m.clear_fault()
    assert (s.online, s.faults) == (True, ())
    m.start_job("O3", CUP)


def test_fault_when_idle_takes_machine_offline(m):
    m.inject_fault(FaultCode.WATER_TEMP_LOW)
    assert not m.status().online


def test_clear_fault_returns_fresh_busy_state(m, clock):
    """BUG-06 回归：制作刚好结束时清故障，返回的 busy 必须已经刷新。"""
    m.start_job("O1", CUP)
    clock.advance(JOB_MS)
    s = m.clear_fault()
    assert (s.online, s.busy, s.faults) == (True, False, ())


# ---------------------------------------------------------------- MAC-05 加分项
#
# 分步骤、热饮加热、杯子耗尽是正式模拟器的真实感增强，参考实现没有这些行为，
# 因此只对 [real] 断言；[reference] 跳过，进度表仍记为完成。


def _require_real_machine(system):
    if "machine" not in system.real:
        pytest.skip("MAC-05 真实感行为只在正式模拟器上验证")


def _steps_seen(m, order_id, clock):
    seen = []
    for _ in range(JOB_MS // 100):
        job = m.job_status(order_id)
        if job.state == JobState.RUNNING and (not seen or seen[-1] != job.step):
            seen.append(job.step)
        clock.advance(100)
    return seen


def test_real_iced_drink_runs_through_all_steps(system, m, clock):
    _require_real_machine(system)
    m.start_job("O1", {"black_tea": 200, "ice": 80, "syrup": 9, "pearl": 40, "cup": 1})
    assert _steps_seen(m, "O1", clock) == ["落杯", "加冰", "注入饮品", "加糖", "加料", "封口"]


def test_real_hot_drink_heats_instead_of_ice(system, m, clock):
    _require_real_machine(system)
    m.start_job("O1", {"black_tea": 200, "milk": 150, "cup": 1})
    steps = _steps_seen(m, "O1", clock)
    assert steps == ["落杯", "加热", "注入饮品", "封口"]
    assert "加冰" not in steps


def test_real_cups_exhaustion_reports_out_of_cups(system, m, clock):
    _require_real_machine(system)
    m.set_cups_left(1)
    m.start_job("O1", CUP)
    clock.advance(JOB_MS)
    assert code_of(m.start_job, "O2", CUP) == ErrorCode.MACHINE_UNAVAILABLE
    state = m.status()
    assert not state.online
    assert FaultCode.OUT_OF_CUPS in state.faults
