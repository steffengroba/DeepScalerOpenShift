"""Collect DeepScaler features from OpenShift's built-in monitoring API.

Set PROMETHEUS_URL to the OpenShift Thanos Querier route and
PROMETHEUS_TOKEN to an authorized bearer token. No standalone Prometheus or
NodePort is required. App request/latency metrics still need to be scraped by
OpenShift monitoring (for example via a ServiceMonitor).
"""

import datetime
import os
import time
from typing import Any

import numpy as np
import pandas as pd
import requests

PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "").rstrip("/")
PROMETHEUS_TOKEN = os.getenv("PROMETHEUS_TOKEN", "")
PROMETHEUS_CA_FILE = os.getenv("PROMETHEUS_CA_FILE") or True
namespace = os.getenv("TARGET_NAMESPACE", "boutiquessj")
interval = int(os.getenv("METRICS_INTERVAL", "120"))
services = ["adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice", "frontend", "paymentservice", "productcatalogservice", "recommendationservice", "shippingservice"]
metrics = ["cpu", "res", "req", "pod"]
training_root_dir = ""


def _selector(namespace: str, svc_name: str) -> str:
    # Quote literal values so an environment-provided namespace/service name
    # cannot alter the PromQL selector.
    ns = namespace.replace("\\", "\\\\").replace('"', '\\"')
    svc = svc_name.replace("\\", "\\\\").replace('"', '\\"')
    return f'namespace="{ns}",pod=~"{svc}-.*"'


def query_prometheus(expression: str) -> list[dict[str, Any]]:
    if not PROMETHEUS_URL:
        raise RuntimeError("PROMETHEUS_URL must be the OpenShift Thanos Querier route")
    if not PROMETHEUS_TOKEN:
        raise RuntimeError("PROMETHEUS_TOKEN must contain an OpenShift bearer token")
    response = requests.get(
        f"{PROMETHEUS_URL}/api/v1/query",
        params={"query": expression},
        headers={"Authorization": f"Bearer {PROMETHEUS_TOKEN}"},
        timeout=20,
        verify=PROMETHEUS_CA_FILE,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") != "success":
        raise RuntimeError(f"Prometheus query failed: {payload}")
    return payload.get("data", {}).get("result", [])


def _scalar(expression: str, default: float = 0.0) -> float:
    results = query_prometheus(expression)
    if not results:
        return default
    value = results[0].get("value", [None, "NaN"])[1]
    try:
        number = float(value)
        return number if np.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def fetch_cpu_usage(svc_name, namespace=namespace, interval=30):
    sel = _selector(namespace, svc_name)
    # Return CPU usage as a fraction of configured CPU limits, matching the
    # feature scale expected by the original model. Values are cores/cores.
    return _scalar(
        f'sum(rate(container_cpu_usage_seconds_total{{{sel},container!="",container!="POD"}}[{int(interval)}s])) '
        f'/ clamp_min(sum(kube_pod_container_resource_limits{{{sel},resource="cpu",unit="core"}}), 0.001)'
    )


def fetch_mem_usage(svc_name, namespace=namespace):
    sel = _selector(namespace, svc_name)
    return _scalar(
        f'sum(container_memory_working_set_bytes{{{sel},container!="",container!="POD"}}) '
        f'/ clamp_min(sum(kube_pod_container_resource_limits{{{sel},resource="memory",unit="byte"}}), 1)'
    )


def fetch_res_time(svc_name, namespace=namespace, interval=30):
    # Preserves upstream Istio series when available. They must be exposed to
    # OpenShift's user-workload monitoring for these queries to return data.
    return _scalar(
        f'sum(rate(istio_request_duration_milliseconds_sum{{reporter="destination",'
        f'destination_workload_namespace="{namespace}",destination_workload="{svc_name}"}}[{int(interval)}s])) '
        f'/ clamp_min(sum(rate(istio_request_duration_milliseconds_count{{reporter="destination",'
        f'destination_workload_namespace="{namespace}",destination_workload="{svc_name}"}}[{int(interval)}s])), 0.001) / 1000'
    )


def fetch_req(svc_name, namespace=namespace, interval=30):
    return _scalar(
        f'sum(rate(istio_requests_total{{destination_workload_namespace="{namespace}",'
        f'destination_workload="{svc_name}"}}[{int(interval)}s]))'
    )


def fetch_prior_req(svc_name, namespace=namespace, interval=30, delta=30):
    expression = (
        f'sum(rate(istio_requests_total{{destination_workload_namespace="{namespace}",'
        f'destination_workload="{svc_name}"}}[{int(interval)}s]))'
    )
    results = query_prometheus(expression + f" @ {int(time.time() - delta)}")
    if not results:
        return 0
    try:
        value = float(results[0]["value"][1])
        return int(value) if np.isfinite(value) else 0
    except (KeyError, TypeError, ValueError):
        return 0


def fetch_pods(svc_name, namespace=namespace):
    return int(_scalar(
        f'kube_deployment_status_replicas_available{{namespace="{namespace}",deployment="{svc_name}"}}'
    ))


def save_fetch_data(svc_name, mode, start_time, latest_time, interval, save_file, namespace=namespace):
    if mode not in {"cpu", "mem", "res", "req", "pod"}:
        raise ValueError(f"Unsupported metric mode: {mode}")
    with open(save_file, "w", encoding="utf-8") as output:
        for offset in range(0, int(latest_time), int(interval)):
            timestamp = int(start_time.timestamp()) + offset
            # Prometheus instant-query timestamp lets DeepScaler construct a
            # time series while querying the cluster's standard monitoring API.
            expression = _metric_expression(mode, svc_name, namespace, interval)
            result = query_prometheus(expression + f" @ {timestamp}")
            value = 0.0
            if result:
                try:
                    candidate = float(result[0]["value"][1])
                    if np.isfinite(candidate):
                        value = candidate
                except (KeyError, TypeError, ValueError):
                    pass
            output.write(f"{value}\n")


def _metric_expression(mode, svc_name, namespace, sample_interval):
    sel = _selector(namespace, svc_name)
    if mode == "cpu":
        return (f'sum(rate(container_cpu_usage_seconds_total{{{sel},container!="",container!="POD"}}[{int(sample_interval)}s])) '
                f'/ clamp_min(sum(kube_pod_container_resource_limits{{{sel},resource="cpu",unit="core"}}), 0.001)')
    if mode == "mem":
        return (f'sum(container_memory_working_set_bytes{{{sel},container!="",container!="POD"}}) '
                f'/ clamp_min(sum(kube_pod_container_resource_limits{{{sel},resource="memory",unit="byte"}}), 1)')
    if mode == "res":
        return (f'sum(rate(istio_request_duration_milliseconds_sum{{reporter="destination",destination_workload_namespace="{namespace}",'
                f'destination_workload="{svc_name}"}}[{int(sample_interval)}s])) / '
                f'clamp_min(sum(rate(istio_request_duration_milliseconds_count{{reporter="destination",destination_workload_namespace="{namespace}",'
                f'destination_workload="{svc_name}"}}[{int(sample_interval)}s])), 0.001) / 1000')
    if mode == "req":
        return (f'sum(rate(istio_requests_total{{destination_workload_namespace="{namespace}",'
                f'destination_workload="{svc_name}"}}[{int(sample_interval)}s]))')
    if mode == "pod":
        return f'kube_deployment_status_replicas_available{{namespace="{namespace}",deployment="{svc_name}"}}'
    raise ValueError(f"Unsupported metric mode: {mode}")


def save_all_fetch_data(times=None, start_iter=1, root_dir="/data/", interval=interval, services=services, metrics=metrics, namespace=namespace):
    times = times or []
    os.makedirs(root_dir, exist_ok=True)
    for i, (start_time, end_or_duration) in enumerate(times):
        start_time = datetime.datetime.strptime(start_time, "%Y-%m-%d %H:%M:%S") if isinstance(start_time, str) else start_time
        if isinstance(end_or_duration, str):
            end_time = datetime.datetime.strptime(end_or_duration, "%Y-%m-%d %H:%M:%S")
            duration = int((end_time - start_time).total_seconds())
        else:
            duration = int(end_or_duration)
        iteration = start_iter + i
        for svc in services:
            for metric in metrics:
                path = os.path.join(root_dir, f"{iteration}_{svc}_{metric}.log")
                save_fetch_data(svc, metric, start_time, duration, interval, path, namespace=namespace)


def load_fetch_data(root_dir, start_iter=1, end_iter=None, services=services, metrics=metrics) -> pd.DataFrame:
    end_iter = end_iter or start_iter
    data = {svc: {metric: [] for metric in metrics} for svc in services}
    for svc in services:
        for metric in metrics:
            for iteration in range(start_iter, end_iter + 1):
                path = os.path.join(root_dir, f"{iteration}_{svc}_{metric}.log")
                with open(path, "r", encoding="utf-8") as source:
                    data[svc][metric].extend(float(line) for line in source)
    columns = [svc + "_" + metric for svc in services for metric in metrics]
    rows = [data[svc][metric] for svc in services for metric in metrics]
    return pd.DataFrame(np.array(rows).T, columns=columns)


def load_processed_fetch_data(iternums=(1, 2), root_dir=training_root_dir, metrics=metrics):
    if isinstance(iternums, int):
        iternums = (iternums,)
    data_df = load_fetch_data(root_dir, min(iternums), max(iternums), metrics=metrics)
    D, width = [], len(metrics)
    for row in data_df.values:
        for index in range(0, len(row), width):
            D.append([index // width + 1] + list(row[index:index + width]))
    data_df = pd.DataFrame(D, columns=["svc"] + metrics)
    if "pod" in data_df:
        data_df["pod"] = data_df["pod"].astype(int)
    return data_df


if __name__ == "__main__":
    if not PROMETHEUS_URL or not PROMETHEUS_TOKEN:
        raise SystemExit("Set PROMETHEUS_URL and PROMETHEUS_TOKEN before collecting metrics")
    print("OpenShift monitoring API reachable; up series:", len(query_prometheus("up")))
