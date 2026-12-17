# OpsPilot architecture

```mermaid
flowchart TD
    G[GitHub main] -->|poll every five minutes| J[Jenkins]
    J --> T[Isolated tests and image builds]
    T --> W[Nginx website on 8081]
    T -->|reviewed API promotion| A[FastAPI and incident engine]
    U[Operator via SSH] --> W
    U --> P[Nginx HTTPS on 8443]
    P --> A
    H[RHEL collector] -->|read-only sample| A
    H -->|HTTP check| W
    A --> S[(SQLite volume)]
    A -->|optional redacted manual investigation| M[OpenAI]
    B[Prometheus] -->|scrape| A
    B --> D[Alertmanager]
    D -->|internal notifications| A
    A -->|alert counts and names| L[Loki]
    U --> F[Grafana on 3000]
    F --> B
    F --> L
```

The existing native dashboard remains available on its separate tunnel. The static landing page links to that dashboard. The Compose API can read host observations through a file mount and never receives a Docker socket. Deployment and manual recovery run outside the model. A release is verified only after checking Jenkins, API health, real host services and monitoring targets.
