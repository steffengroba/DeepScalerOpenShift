# DeepScaler auf dem Mac M4

## Aufteilung

DeepScaler-Modell und Inferenz laufen lokal auf dem Mac. OpenShift hostet die Microservices, das eingebaute Monitoring und die optionale Grafana-Instanz. Der Mac liest Metriken über die authentisierte Thanos-Querier-API und skaliert Deployments über die OpenShift Kubernetes API.

## Python und MPS

```bash
cd /path/to/DeepScaler
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-mac-m4.txt
```

`config/train_dataset_m4.yaml` setzt `device: mps` und enthält die 10 Benchmark-Services. Wenn MPS nicht verfügbar ist, startet der Code mit CPU. Für einzelne Operatoren ohne MPS-Implementierung kann `PYTORCH_ENABLE_MPS_FALLBACK=1` helfen. Für echtes Training braucht `data/dataset_s` die vom Modell erwarteten Trainingsdaten; der angefügte ZIP-Stand enthält diesen Datenbestand nicht vollständig.

## Zugriff auf OpenShift

`metrics_fetch.py` fragt den OpenShift Thanos Querier ab. `k8sop.py` nutzt den aktiven lokalen `KUBECONFIG`-Kontext für Scale-Aktionen.

```bash
oc login https://api.<cluster>:6443
export KUBECONFIG="$HOME/.kube/config"
export PROMETHEUS_URL="https://<thanos-querier-route-host>"
export PROMETHEUS_TOKEN="$(oc create token deepscaler-monitor -n deepscaler)"
export TARGET_NAMESPACE="deepscaler-workloads"
export DEEPSCALER_DRY_RUN=true
export DEEPSCALER_DATA_DIR="./runtime_data"
```

Den Routehost ermittelst du mit `oc get route thanos-querier -n openshift-monitoring`. Der OpenShift-Manifest-Satz erstellt den Monitoring-ServiceAccount mit `cluster-monitoring-view`; dessen Token ist nur zeitlich begrenzt gültig. Der angemeldete Kubernetes-Benutzer in `KUBECONFIG` braucht separat die namespaced `deployments/scale`-Rechte. TLS-Prüfung bleibt aktiviert. Falls die Route-CA auf dem Mac nicht vertraut wird, `PROMETHEUS_CA_FILE` auf die zuständige CA-Datei setzen.

Zum Start bleibt Dry-Run aktiv. Vor echten Scale-Änderungen den Benchmarknamespace, Modelloutput und Replica-Grenzen prüfen. Grenzen: `DEEPSCALER_MIN_REPLICAS` und `DEEPSCALER_MAX_REPLICAS` (Default 1 und 10).

```bash
python predict_scale.py \
  --model_config_path config/train_dataset_m4.yaml \
  --model_save_path model_states/AdapGLA/AdapGLA.pkl \
  --adj_mx_path model_states/AdapGLA/best_adj_mx.npy
```

## Metrikvoraussetzungen

CPU, Memory und Replikazahlen kommen aus OpenShift Container Metrics und kube-state-metrics. Request- und Latenzfeatures brauchen weiterhin die Istio-Metriken aus dem Originalmodell. OpenShift User Workload Monitoring muss dafür die Instrumentierung des Benchmark-Workloads scrapen. Ohne diese Serien liefert der Query für `req` bzw. `res` null; nicht mit einem solchen Datensatz trainieren oder automatisch skalieren.
