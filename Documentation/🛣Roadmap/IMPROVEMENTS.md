# 🛣 Improvements — WEB.OsApi (from the 2026-10-30 architecture audit)

What this repo should change to meet the standard, most valuable first. Source: [🔍Audits/ARCHITECTURE-AUDIT.md](../%F0%9F%94%8DAudits/ARCHITECTURE-AUDIT.md).
← [Roadmap](INDEX.md)

All audit items delivered — see [🌍Publishing/DELIVERY.md](../%F0%9F%8C%8DPublishing/DELIVERY.md).

Open in the audit: finding 3 (needs owner: install `netgear-cli` on the bench host) and finding 4 (needs owner: the host firewall. DockTor's labels listener is live on 172.17.0.1:8766 and the relay answers 503 until UFW lets the stack bridge in: `sudo ufw allow in on br-d9a9540c8106 from 172.22.0.0/16 to 172.17.0.1 port 8766 proto tcp`).
