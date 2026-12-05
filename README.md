# TaskPulse

TaskPulse is a task management web application used to demonstrate a complete DevOps workflow.

- Frontend: static HTML, CSS and JavaScript served by unprivileged nginx, which also proxies `/api` to the backend.
- Backend: Python Flask REST API (gunicorn) with PostgreSQL persistence and Prometheus metrics at `/metrics`.
- CI: GitHub Actions runs lint and tests against a real PostgreSQL service, builds and pushes both images, scans them with Trivy, and commits the new image tag to `k8s/kustomization.yaml`.
- CD: Argo CD watches the `k8s/` directory and syncs the cluster automatically (GitOps).
- Kubernetes: StatefulSet for PostgreSQL, Deployments with probes and resource limits, HPA, Ingress, rolling updates.
- Monitoring: kube-prometheus-stack with a ServiceMonitor, alert rules and a provisioned Grafana dashboard.

Local run: `docker compose up --build`, then open http://localhost:8080.
