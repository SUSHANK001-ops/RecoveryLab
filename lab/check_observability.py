"""Live CI assertions against the Prometheus and Grafana port-forwards."""
import base64
import json
import sys
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROMETHEUS = "http://127.0.0.1:19090"
GRAFANA = "http://127.0.0.1:13000"


def get_json(url, headers=None):
    with urlopen(Request(url, headers=headers or {}), timeout=5) as response:
        return json.load(response)


def metric(expression):
    body = get_json(PROMETHEUS + "/api/v1/query?" + urlencode({"query": expression}))
    if body["status"] != "success" or len(body["data"]["result"]) != 1:
        raise AssertionError(f"No single sample for {expression}")
    return float(body["data"]["result"][0]["value"][1])


def eventually(check, timeout=120):
    end = time.monotonic() + timeout
    while True:
        try:
            check()
            return
        except (AssertionError, URLError, OSError, KeyError, ValueError) as exc:
            if time.monotonic() >= end:
                raise AssertionError(f"Observability assertion timed out: {exc}") from exc
            time.sleep(5)


def success():
    assert metric('up{job="recoverylab"}') == 1
    assert metric('recoverylab_report_count{status="passed"}') == 1
    assert metric('recoverylab_report_count{status="failed"}') == 0
    assert metric("recoverylab_last_run_success") == 1
    assert metric("recoverylab_last_archive_integrity_success") == 1
    assert metric("recoverylab_last_data_integrity_success") == 1
    assert metric("recoverylab_last_cleanup_success") == 1
    assert metric("recoverylab_last_restore_seconds") >= 0
    assert metric("recoverylab_last_verification_seconds") >= 0
    assert metric("recoverylab_invalid_report_count") == 0


def failure():
    assert metric('recoverylab_report_count{status="passed"}') == 1
    assert metric('recoverylab_report_count{status="failed"}') == 1
    assert metric("recoverylab_last_run_success") == 0
    assert metric("recoverylab_last_success_timestamp_seconds") > 0
    assert metric("recoverylab_invalid_report_count") == 0
    assert metric('ALERTS{alertname="RecoveryLabLatestRunFailed",alertstate="firing"}') == 1


def grafana():
    auth = base64.b64encode(b"admin:recoverylab-grafana-local-demo-only").decode("ascii")
    headers = {"Authorization": "Basic " + auth}
    dashboard = get_json(GRAFANA + "/api/dashboards/uid/recoverylab", headers)
    assert dashboard["dashboard"]["uid"] == "recoverylab"
    assert len(dashboard["dashboard"]["panels"]) >= 10
    ds = get_json(GRAFANA + "/api/datasources/uid/recoverylab-prometheus", headers)
    assert ds["type"] == "prometheus"


if __name__ == "__main__":
    if sys.argv[1:] == ["passed"]:
        eventually(success)
        eventually(grafana)
        print("Persistent report metrics and Grafana provisioning passed.")
    elif sys.argv[1:] == ["failed"]:
        eventually(failure)
        print("Failed-recovery metrics and firing alert passed.")
    else:
        raise SystemExit("Specify passed or failed.")
