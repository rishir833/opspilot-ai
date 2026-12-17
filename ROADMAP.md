# OpsPilot AI | 18-phase lab roadmap

17 December 2026. The deployed release is 17a3197. Local acceptance tooling and documentation are separate.

| Phase | Milestone | Evidence |
|---|---|---|
| 1 | RHEL 9 | Live VM |
| 2 | SSH and networking | Local port forwards verified |
| 3 | Python and FastAPI | Health response verified |
| 4 | OpenAI integration | Configured earlier. Optional live recheck skipped |
| 5 | Dashboard | Native and HTTPS interfaces responded |
| 6 | Service monitoring | Fresh host telemetry and six active units |
| 7 | Nginx, Docker and Jenkins | Services active |
| 8 | Jenkins configuration | Pipeline execution verified |
| 9 | First pipeline | Jobs running |
| 10 | Jenkins and Docker | Test and release builds passed |
| 11 | Containerize OpsPilot | API running under Compose, persistent SQLite |
| 12 | GitHub | Remote main verified |
| 13 | CI/CD | Website automated, API promotion manual |
| 14 | Nginx reverse proxy | Pinned TLS and restricted paths verified |
| 15 | Monitoring and alerts | Grafana, Loki, Prometheus and Alertmanager verified. Webhook lifecycle simulated |
| 16 | Incident management | Offline detection and audit tested. Model response and fallback simulated |
| 17 | Failure and recovery | Disposable container recovery, isolated replay and database restore passed |
| 18 | Documentation | HANDOVER.html, STACK.md and RUNBOOK.md |

Live external paging, an actual production outage and cloud infrastructure are outside this lab verification.
