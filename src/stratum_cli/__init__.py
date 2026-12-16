# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Console entry points for the vault tools in AI-Agent/scripts.

`stratum [--vault PATH] [--envelope] <tool> [args…]` is the frozen command line (cli_version 1): main.stratum parses
the frozen options, and envelope.wrap gives the JSON envelope. The `stratum-*` commands run one tool each. The mother
vault writes the contract (frozen options, envelope keys, full option names only, the old line kept) in
AI-Agent/cli-contract.md, which a release does not ship.
"""
