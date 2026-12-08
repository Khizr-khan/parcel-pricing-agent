Pricing POC - FedEx Ground single-piece (independent demo; public 2026 list rates, made-up customer/contract/costs)

New: optimize_discounts (different change per cell, priorities, caps, keep ranges), 🔒 weight-break locks, dilution table.

Files (same pattern as the bearing project)
  settings.py   all knobs: model, budget, tool costs + descriptions, guardrail limits, system prompt
  tools.py      the tools the agent can call (plain Python over the engine; writes only to a DRAFT)
  harness.py    the loop around the LLM: tool menu, budget, forced final answer, fallback model, logs
  engine.py     pricing + P&L calculator (no AI)
  app.py        the UI (Shipments, Discounts, Surcharges, P&L + agent chat with Apply/Discard)
  run.py        test the agent from Command Prompt without the UI
  make_data.py  rebuilds the two CSVs (only if you change the data)
  runs\         a log file per chat message (created automatically)

Run the UI          streamlit run app.py --server.runOnSave true
Test without UI     python run.py "Increase total revenue by 1% by adjusting OB/3P discounts only in the 6-10 lb break"
