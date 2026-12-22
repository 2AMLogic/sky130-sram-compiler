"""Reduced single-vector cocotb regression for the first ss_n40C_1v28 SDF failure.

Replays only the first write vector of test_sram_ctrl.write_read_walk
(we=1, addr=0x00, din=0x5A5A5A5A) against layout/control/sram_ctrl_routed.v
under the exact same 10 ns clock, reset sequence, and 1 ns post-edge sample
as rtl/tb/cocotb/test_sram_ctrl.py.

When SDF_TRACE_OUT is set in the environment, observes the full 25..75 ns
window without aborting at 31 ns and writes exact picosecond samples and
transitions to that JSON path.
"""
import json
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

FIRST_ADDR = 0x00
FIRST_DIN = 0x5A5A5A5A


def _strobes(dut):
    return (int(dut.pch.value), int(dut.wl_en.value), int(dut.sae.value), int(dut.wen.value))


def _write_trace(path, payload):
    with open(path, "w") as fh:
        json.dump(payload, fh, indent=2)


def _snapshot(dut):
    tb = getattr(dut, "klt_sdf_dut", dut)
    core = getattr(tb, "dut", None)
    snap = {
        "t_ps": round(get_sim_time("ps")),
        "ready": str(dut.ready.value),
        "pch": str(dut.pch.value),
        "wl_en": str(dut.wl_en.value),
        "sae": str(dut.sae.value),
        "wen": str(dut.wen.value),
        "addr_q": str(dut.addr_q.value),
        "din_q": str(dut.din_q.value),
    }
    if core is not None and hasattr(core, "ph"):
        snap["ph"] = str(core.ph.value)
    return snap


async def _watch(name, handle, events):
    prev = str(handle.value)
    while True:
        await handle.value_change
        cur = str(handle.value)
        if cur != prev:
            events.append({"t_ps": round(get_sim_time("ps")), "signal": name, "from": prev, "to": cur})
            prev = cur


@cocotb.test()
async def first_write_vector_acceptance(dut):
    trace_out = os.environ.get("SDF_TRACE_OUT", "")
    events = []
    if trace_out:
        for sig in ("clk", "ce", "we", "ready", "pch", "wl_en", "sae", "wen"):
            cocotb.start_soon(_watch(sig, getattr(dut, sig), events))
        tb = getattr(dut, "klt_sdf_dut", dut)
        core = getattr(tb, "dut", None)
        if core is not None:
            for sig in (
                "clknet_0_clk",
                "clknet_3_4__leaf_clk",
                "clknet_3_3__leaf_clk",
                "clknet_3_1__leaf_clk",
                "ph",
                "we_q",
                "_001_",
                "_070_",
            ):
                try:
                    handle = core[sig]
                except KeyError:
                    handle = getattr(core, sig, None)
                if handle is not None:
                    cocotb.start_soon(_watch(f"dut.{sig}", handle, events))

    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.ce.value = 0
    dut.we.value = 0
    dut.addr.value = 0
    dut.din.value = 0
    await Timer(23, unit="ns")
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)

    dut.ce.value = 1
    dut.we.value = 1
    dut.addr.value = FIRST_ADDR
    dut.din.value = FIRST_DIN
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

    if trace_out:
        samples = {"t31": _snapshot(dut)}
        dut.ce.value = 0
        dut.we.value = 0
        for label in ("t41", "t51", "t61", "t71"):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            samples[label] = _snapshot(dut)
        filtered = [e for e in events if 25000 <= e["t_ps"] <= 75000]
        _write_trace(trace_out, {"samples": samples, "events": filtered})
        return

    dut.ce.value = 0
    dut.we.value = 0
    assert not int(dut.ready.value), "ready must drop on acceptance"
    assert _strobes(dut) == (0, 1, 0, 1), f"WL phase strobes {_strobes(dut)}"
    assert int(dut.addr_q.value) == FIRST_ADDR and int(dut.din_q.value) == FIRST_DIN

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert _strobes(dut) == (0, 1, 0, 1), f"EVAL phase strobes {_strobes(dut)}"

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert _strobes(dut) == (1, 0, 0, 0), f"REST phase strobes {_strobes(dut)}"
    assert not int(dut.ready.value)

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.ready.value), "ready must be back after the REST phase"
    assert _strobes(dut) == (1, 0, 0, 0)
    await FallingEdge(dut.clk)
