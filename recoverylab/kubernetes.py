"""Generate a recovery-only Kubernetes Job for the disposable kind lab."""
from __future__ import annotations

import re
import uuid

from .postgres import LabError
from .faults import LAB_FAULTS

NAMESPACE = "recoverylab"
SECRET = "recoverylab-lab"
IMAGE = "recoverylab:1.0.0"
BACKUP_ID = re.compile(r"[0-9a-f]{32}")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def secret_env(name: str, key: str) -> dict:
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": SECRET, "key": key}}}


def env(name: str, value: str) -> dict:
    return {"name": name, "value": value}


def _security(*, readonly: bool = False) -> dict:
    return {
        "allowPrivilegeEscalation": False,
        "runAsNonRoot": True,
        "runAsUser": 999,
        "runAsGroup": 999,
        "readOnlyRootFilesystem": readonly,
        "capabilities": {"drop": ["ALL"]},
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def make_job(backup_id: str, name: str | None = None, image: str = IMAGE, *, persist_reports: bool = False, lab_fault: str | None = None) -> dict:
    if lab_fault is not None and lab_fault not in LAB_FAULTS:
        raise LabError("Unknown lab fault.")
    if not BACKUP_ID.fullmatch(backup_id):
        raise LabError("Backup ID must contain exactly 32 lowercase hexadecimal characters.")
    name = name or f"recoverylab-{backup_id[:10]}-{uuid.uuid4().hex[:8]}"
    if not DNS_LABEL.fullmatch(name):
        raise LabError("Job name must be a valid lowercase Kubernetes DNS label.")
    if not image or any(char.isspace() for char in image):
        raise LabError("Invalid worker container image.")
    labels = {"app.kubernetes.io/name": "recoverylab", "app.kubernetes.io/component": "recovery-job"}
    sidecar = {
        "name": "postgres",
        "image": "postgres:17-bookworm",
        "restartPolicy": "Always",
        "args": ["postgres", "-c", "listen_addresses=127.0.0.1"],
        "env": [env("PGDATA", "/var/lib/postgresql/data/pgdata"),
                env("POSTGRES_DB", "postgres"),
                secret_env("POSTGRES_PASSWORD", "postgres-password")],
        "startupProbe": {
            "exec": {"command": ["pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "postgres"]},
            "periodSeconds": 2, "failureThreshold": 60, "timeoutSeconds": 2,
        },
        "securityContext": _security(),
        "resources": {"requests": {"cpu": "100m", "memory": "128Mi"},
                      "limits": {"cpu": "1", "memory": "512Mi"}},
        "volumeMounts": [{"name": "postgres-data", "mountPath": "/var/lib/postgresql/data"},
                         {"name": "postgres-socket", "mountPath": "/var/run/postgresql"}],
    }
    verifier = {
        "name": "verifier",
        "image": image,
        "imagePullPolicy": "IfNotPresent",
        "args": ["--postgres-adapter", "local-recovery", "verify-s3",
                 backup_id, "--reports-dir", "/tmp/reports"],
        "env": [
            secret_env("PGPASSWORD", "postgres-password"),
            secret_env("AWS_ACCESS_KEY_ID", "storage-access"),
            secret_env("AWS_SECRET_ACCESS_KEY", "storage-secret"),
            env("AWS_DEFAULT_REGION", "us-east-1"),
            env("RECOVERYLAB_S3_ENDPOINT", "http://rustfs.recoverylab.svc.cluster.local:9000"),
            env("RECOVERYLAB_S3_BUCKET", "recoverylab"),
            env("RECOVERYLAB_S3_PREFIX", "backups"),
            env("RECOVERYLAB_K8S_LAB_HTTP", "1"),
            env("PYTHONDONTWRITEBYTECODE", "1"),
        ],
        "securityContext": _security(readonly=True),
        "resources": {"requests": {"cpu": "100m", "memory": "128Mi"},
                      "limits": {"cpu": "1", "memory": "512Mi"}},
        "volumeMounts": [{"name": "worker-tmp", "mountPath": "/tmp"}],
    }
    volumes = [
        {"name": "postgres-data", "emptyDir": {"sizeLimit": "1Gi"}},
        {"name": "postgres-socket", "emptyDir": {}},
        {"name": "worker-tmp", "emptyDir": {"sizeLimit": "1Gi"}},
    ]
    if persist_reports:
        verifier["args"][-1] = "/reports"
        verifier["volumeMounts"].append({"name": "reports", "mountPath": "/reports"})
        volumes.append({"name": "reports", "persistentVolumeClaim": {"claimName": "recoverylab-reports"}})
    if lab_fault is not None:
        verifier["args"].extend(["--lab-fault", lab_fault])
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": name, "namespace": NAMESPACE, "labels": labels},
        "spec": {
            "backoffLimit": 0, "activeDeadlineSeconds": 600, "ttlSecondsAfterFinished": 3600,
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "automountServiceAccountToken": False,
                    "restartPolicy": "Never",
                    "securityContext": {"runAsNonRoot": True, "fsGroup": 999,
                                        "seccompProfile": {"type": "RuntimeDefault"}},
                    "initContainers": [sidecar],
                    "containers": [verifier],
                    "volumes": volumes,
                },
            },
        },
    }
