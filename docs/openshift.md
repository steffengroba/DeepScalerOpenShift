# OpenShift-Integration mit dem Standardmonitoring

## Verwendete OpenShift-Komponenten

DeepScaler fragt die OpenShift Monitoring APIs ab. Es wird kein zusätzlicher Prometheus-Server installiert. Der Mac fragt den authentisierten **Thanos Querier** des OpenShift Monitoring Stacks ab; die Grafana-Instanz nutzt dieselbe API. Der OpenShift Monitoring Stack stellt die Plattformmetriken bereit. Für Metriken aus einem Anwendungsnamespace muss User Workload Monitoring aktiviert sein und der Workload passend instrumentiert sowie gescrapt werden.

Die Route zum Thanos Querier anzeigen:

```bash
oc get route thanos-querier -n openshift-monitoring
```

Je nach OpenShift-Version/Installation kann der Route-Name abweichen. Den Host in `PROMETHEUS_URL` übernehmen, ohne `/api/v1/query` anzuhängen.

## Monitoring-Rechte

`openshift/base/monitoring-rbac.yaml` legt den ServiceAccount `deepscaler-monitor` an und bindet ihm die eingebaute Clusterrolle `cluster-monitoring-view`. Das ist eine clusterweite, lesende Metrikberechtigung. Der Beispieltoken ist zeitlich begrenzt:

```bash
oc apply -k openshift/base
oc create token deepscaler-monitor -n deepscaler
```

Der erzeugte ServiceAccount-Token kann als `PROMETHEUS_TOKEN` für den Mac gesetzt werden. Der Mac nutzt weiterhin seinen `KUBECONFIG`-Benutzer für Scale-Aufrufe; dieser Benutzer braucht separat die namespaced Scale-Rolle. Token nicht in Git einchecken. Für Grafana denselben oder einen separaten Monitoring-ServiceAccount-Token als Secret setzen. Dashboard-Queries sollen stets auf den Benchmark-Namespace eingeschränkt bleiben.

Die eingebaute Monitoring-Rolle ist nötig, damit der Thanos Querier die API-Anfrage autorisiert. Die Metriken selbst kommen aus OpenShift Prometheus. Der Mac braucht keinen Zugriff auf Prometheus-Pods, keinen NodePort und keinen ungeschützten Prometheus-Route.

## User Workload Monitoring und App-Metriken

CPU, Memory und Replikazahlen werden aus den von OpenShift bereitgestellten Container- und kube-state-metrics gelesen. `istio_requests_total` und `istio_request_duration_milliseconds_*` werden nur geliefert, wenn der Workload diese Istio-Telemetrie exponiert und OpenShift User Workload Monitoring sie scrapt. Ohne Request-/Latenzmetriken kann der Code diese Feature-Werte nicht aus dem Nichts erzeugen; die Modellinputs wären dann unvollständig. Alternativ müssen die Anwendungen eigene äquivalente Prometheus-Metriken bereitstellen und die Queries im Modell-Datenvertrag angepasst werden.

Bei aktiviertem User Workload Monitoring ServiceMonitor/PodMonitor im Workloadnamespace definieren. Prüfen, dass `up`, `container_cpu_usage_seconds_total`, `container_memory_working_set_bytes`, `kube_pod_container_resource_limits` und `kube_deployment_status_replicas_available` für das Zielprojekt in OpenShift-Metriken erscheinen. `container_cpu_usage_seconds_total` und die kube-state-metrics können je nach Cluster-Version/Monitoring-Konfiguration unterschiedliche Labels haben; die PromQL-Queries in `metrics_fetch.py` entsprechend gegen den Metrics-Browser verifizieren.

## Grafana

OpenShift enthält Prometheus und die Webconsole-Monitoringseiten, aber keine allgemeine Grafana-Instanz für diesen Anwendungsnamespace. Das `openshift/base`-Kustomize-Paket stellt Grafana als separate Anwendung mit Route und DeepScaler-Dashboard bereit. Vor dem Anwenden beide Secretwerte `grafana-admin` und `grafana-prometheus` ersetzen. In `grafana-prometheus.url` den Thanos-Querier-Routehost einsetzen, zum Beispiel `https://<thanos-querier-host>`; das Token in `grafana-prometheus.token` hinterlegen. Die Route für Grafana verwendet TLS edge.

## Skalierungsrechte

Der Beispiel-ServiceAccount in `deepscaler` ist nur fürs Lesen der Monitoring-API vorgesehen. Für Scale-Schreibzugriff im Benchmarknamespace separate `Role`/`RoleBinding` für `deployments` und `deployments/scale` anlegen; keine Clusterrolle für Skalierung vergeben. Beispiel:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: deepscaler-scale
  namespace: deepscaler-workloads
rules:
  - apiGroups: ["apps"]
    resources: ["deployments"]
    verbs: ["get", "list"]
  - apiGroups: ["apps"]
    resources: ["deployments/scale"]
    verbs: ["get", "patch", "update"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: deepscaler-scale
  namespace: deepscaler-workloads
subjects:
  - kind: User
    name: <OpenShift-user>
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: deepscaler-scale
```

Der Mac-Prozess verwendet den angemeldeten OpenShift-Benutzer in `KUBECONFIG` für Scale-Aufrufe und `PROMETHEUS_TOKEN` für Metriken. Zum Start bleibt `DEEPSCALER_DRY_RUN=true`; erst nach Sichtprüfung mit einem Benchmarknamespace auf `false` setzen.

## Installation Benchmark Projekt

1. Operator installieren
   In der OpenShift-Webkonsole:
1. Öffne Ecosystem → Software Catalog.
2. Suche nach Red Hat OpenShift Service Mesh 3 Operator.
3. Wähle den Red-Hat-Operator, Installationsmodus All namespaces und den stabilen Channel.
4. Installiere ihn und warte, bis der Status Succeeded ist.
   Installiere Service Mesh 3 nicht parallel zu einer vorhandenen Service-Mesh-2-Installation, außer du führst eine unterstützte Migration durch.
2. Istio Control Plane und CNI erstellen
```bash
   oc new-project istio-system
   oc new-project istio-cni
```

Erzeuge danach in der Webkonsole unter Operators → Installed Operators → Red Hat OpenShift Service Mesh 3 Operator jeweils eine Ressource:
- Istio im Projekt istio-system
- IstioCNI im Projekt istio-cni
  Die Operator-Formulare liefern die passenden Standardwerte für die Installation. Warte, bis beide Ressourcen Ready/Healthy melden. Service Mesh 3 verwendet diese beiden Ressourcen für Control Plane und CNI.

3. Train-Ticket-Projekt für Sidecar Injection markieren
```bash  
oc new-project train-ticket
oc get istiorevisions
```
   Wenn die Revision default heißt:
```bash
   oc label namespace train-ticket istio-injection=enabled
```
   Bei einer benannten Revision, zum Beispiel my-mesh:
   oc label namespace train-ticket istio.io/rev=my-mesh
   Danach die drei Train-Ticket-Manifeste mit oc apply deployen. Die Injection erfolgt beim Erzeugen der Pods automatisch; istioctl kube-inject brauchst du in diesem Ablauf nicht. Prüfe anschließend mit oc get pods -n train-ticket, dass die Pods mit Sidecar typischerweise 2/2 Container anzeigen.
4. Ingress-Gateway für das vorhandene Gateway-YAML
   Dein trainticket-gateway.yaml enthält nur Istio-Gateway-Regeln. Es erzeugt selbst keinen Gateway-Pod. OpenShift Service Mesh installiert Gateways nicht automatisch.

Prüfe zuerst, ob bereits ein passender Gateway-Service existiert:
oc get svc -A | grep ingressgateway
Falls keiner existiert, kannst du das Gateway-Injection-Beispiel des Sail Operators im Train-Ticket-Projekt deployen:
```bash
oc apply -n train-ticket \
-f https://raw.githubusercontent.com/istio-ecosystem/sail-operator/main/chart/samples/ingress-gateway.yaml
```
Bei einer benannten Istio-Revision musst du im Gateway-Deployment die Injection-Zuordnung auf diese Revision setzen, wie im Beispiel kommentiert. Danach:
```bash
oc expose service istio-ingressgateway -n train-ticket
oc apply -f benchmarks/train-ticket/trainticket-gateway.yaml
oc get route istio-ingressgateway -n train-ticket
```
Öffne anschließend den Route-Host im Browser. Das Beispiel-Gateway verwendet das Label istio: ingressgateway, passend zum Selector in deinem Train-Ticket-Gateway-YAML.

Noch ein Punkt zu den Benchmark-Manifests: Sie definieren ts-auth-service als LoadBalancer und ts-ui-dashboard als NodePort. Für den Zugriff über das Istio-Gateway sollten beide Services intern als ClusterIP laufen; die zwei sed | oc apply-Befehle aus meiner vorherigen Antwort ändern das beim Anwenden. Train-Ticket besteht aus vielen Deployments und Datenbank-Pods, daher bei CRC besonders auf Pending-Pods und knappe Ressourcen achten.