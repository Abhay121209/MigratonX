"""pytest plugin loaded into the project's test run (stdlib only).

Writes JSON lines to $MIGRATE_EVENTS:
  warning       every recorded warning with file/line
  test          per-phase test outcomes with failure text
  collect_error collection failures
  coverage      which tests executed the lines listed in $MIGRATE_TRACE
"""
import json
import os
import sys
import threading

_EVENTS = os.environ.get("MIGRATE_EVENTS")
_TRACE = os.environ.get("MIGRATE_TRACE")
_current = {"nodeid": ""}
_hits = {}
_targets = {}


def _emit(obj):
    if not _EVENTS:
        return
    with open(_EVENTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj) + "\n")


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def _tracer(frame, event, arg):
    lines = _targets.get(_norm(frame.f_code.co_filename))
    if lines is None:
        return None
    if event == "line" and frame.f_lineno in lines:
        _hits.setdefault((frame.f_code.co_filename, frame.f_lineno), set()).add(_current["nodeid"])
    return _tracer


def pytest_configure(config):
    if _TRACE and os.path.exists(_TRACE):
        with open(_TRACE, encoding="utf-8") as f:
            for path, lines in json.load(f).items():
                _targets[_norm(path)] = set(lines)
        if _targets:
            sys.settrace(_tracer)
            threading.settrace(_tracer)


def pytest_unconfigure(config):
    if _targets:
        sys.settrace(None)
        _emit({"type": "coverage",
               "hits": [[f, line, sorted(ids)] for (f, line), ids in _hits.items()]})


def pytest_runtest_logstart(nodeid, location):
    _current["nodeid"] = nodeid


def pytest_warning_recorded(warning_message, when, nodeid, location):
    _emit({
        "type": "warning",
        "category": warning_message.category.__name__,
        "message": str(warning_message.message),
        "file": warning_message.filename,
        "line": warning_message.lineno,
        "nodeid": nodeid,
        "when": when,
    })


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        _emit({
            "type": "test",
            "nodeid": report.nodeid,
            "when": report.when,
            "outcome": report.outcome,
            "longrepr": report.longreprtext if report.failed else "",
        })


def pytest_collectreport(report):
    if report.failed:
        _emit({"type": "collect_error", "nodeid": report.nodeid, "longrepr": report.longreprtext})
