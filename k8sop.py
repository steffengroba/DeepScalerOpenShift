import os
import kubernetes as k8s


class K8sOp:

    def __init__(self):
        # DeepScaler runs on the Mac; use the current OpenShift login context
        # or the path supplied by KUBECONFIG. Never assume a Linux /root path.
        k8s.config.load_kube_config(config_file=os.getenv("KUBECONFIG"))
        self.k8sapi = k8s.client.CoreV1Api()
        #self.k8sexapi = k8s.client.ExtensionsV1beta1Api()
        self.k8sexapi = k8s.client.AppsV1Api()

    def get_deployment_instance(self, svc_name, namespace):
        k8sres = self.k8sexapi.list_namespaced_deployment(namespace)
        rt = None
        for r in k8sres.items:
            if r.metadata.name == svc_name:
                rt = r
                break
        return rt

    def scale_deployment_by_instance(self, deploy_instance, replicas):
        deploy_instance.spec.replicas = replicas
        k8sres = self.k8sexapi.patch_namespaced_deployment(
            deploy_instance.metadata.name,
            deploy_instance.metadata.namespace,
            deploy_instance
        )
        return k8sres

    def scale_deployment_by_replicas(self, svc_name, namespace, replicas):
        ins = self.get_deployment_instance(svc_name, namespace)
        if ins is None:
            print("Error: No this deployment!!")
            return
        dry_run = os.getenv("DEEPSCALER_DRY_RUN", "true").lower() == "true"
        minimum = int(os.getenv("DEEPSCALER_MIN_REPLICAS", "1"))
        maximum = int(os.getenv("DEEPSCALER_MAX_REPLICAS", "10"))
        replicas = max(minimum, min(maximum, int(replicas)))
        if dry_run:
            print(f"DRY RUN: {namespace}/{svc_name}: {ins.spec.replicas} -> {replicas}")
            return ins
        return self.scale_deployment_by_instance(ins, replicas)
    
    def get_deployment_replicas(self, svc_name, namespace):
        # res = self.k8sexapi.read_namespaced_replica_set(svc_name, namespace)
        res = self.k8sexapi.read_namespaced_deployment_scale(svc_name, namespace)
        return res.spec.replicas
