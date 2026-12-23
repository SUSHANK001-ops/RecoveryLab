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


def get_json(url, headers=None, payload=None):
    headers = dict(headers or {})
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    with urlopen(Request(url, headers=headers, data=body), timeout=10) as response:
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


def resolved():
    # First integration success + two baseline runs + final recovery check.
    assert metric('recoverylab_report_count{status="passed"}') == 4
    # First missing-backup Job + all four fault drills.
    assert metric('recoverylab_report_count{status="failed"}') == 5
    assert metric("recoverylab_last_run_success") == 1
    assert metric("recoverylab_last_data_integrity_success") == 1
    assert metric("recoverylab_invalid_report_count") == 0
    body = get_json(PROMETHEUS + "/api/v1/query?" + urlencode({
        "query": 'ALERTS{alertname="RecoveryLabLatestRunFailed",alertstate=~"pending|firing"}'
    }))
    assert body["status"] == "success" and not body["data"]["result"]


def grafana():
    auth = base64.b64encode(b"admin:recoverylab-grafana-local-demo-only").decode("ascii")
    headers = {"Authorization": "Basic " + auth}
    dashboard = get_json(GRAFANA + "/api/dashboards/uid/recoverylab", headers)
    assert dashboard["dashboard"]["uid"] == "recoverylab"
    assert len(dashboard["dashboard"]["panels"]) >= 10
    ds = get_json(GRAFANA + "/api/datasources/uid/recoverylab-prometheus", headers)
    assert ds["type"] == "prometheus"
    health = get_json(GRAFANA + "/api/datasources/uid/recoverylab-prometheus/health", headers)
    assert health["status"] == "OK", health
    # Verify the actual dashboard query through Grafana's datasource backend,
    # not just that the provisioning API returns a configured datasource.
    panel = next(p for p in dashboard["dashboard"]["panels"] if p["title"] == "Latest recovery")
    target = dict(panel["targets"][0])
    target.update({"intervalMs": 1000, "maxDataPoints": 100, "format": "time_series"})
    now = int(time.time() * 1000)
    query = get_json(GRAFANA + "/api/ds/query", headers,
                     {"queries": [target], "from": str(now - 300_000), "to": str(now)})
    result = query["results"][target["refId"]]
    assert not result.get("error"), result.get("error")
    values = []
    for frame in result["frames"]:
        for index, field in enumerate(frame["schema"]["fields"]):
            if field["type"] == "number":
                values.extend(frame["data"]["values"][index])
    assert values and values[-1] == 1, f"Grafana returned unexpected latest recovery values: {values}"


if __name__ == "__main__":
    if sys.argv[1:] == ["passed"]:
        eventually(success)
        eventually(grafana)
        print("Persistent report metrics, Grafana provisioning and dashboard query passed.")
    elif sys.argv[1:] == ["failed"]:
        eventually(failure)
        print("Failed-recovery metrics and firing alert passed.")
    elif sys.argv[1:] == ["resolved"]:
        eventually(resolved)
        print("Benchmark reports retained and failed-recovery alert resolved.")
    else:
        raise SystemExit("Specify passed, failed or resolved.")
