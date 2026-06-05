---
title: PRAETOR API
emoji: 🏛️
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
short_description: Agentic M&A due-diligence engine — backend API (FastAPI)
---

# PRAETOR API

FastAPI backend for **PRAETOR**, an agentic M&A due-diligence engine. Runs the
specialist agents, synthesis, TRIBUNAL verdict, GLEIF company search, GeoNames
geocoding and the Groq-powered live web pulse. The React + 3D-globe frontend
(deployed separately on Vercel) calls this API.

Health check: `/api/health`. This is a capability demonstration over public data
(SEC EDGAR · GLEIF · OFAC · GDELT · web) — not investment advice.
