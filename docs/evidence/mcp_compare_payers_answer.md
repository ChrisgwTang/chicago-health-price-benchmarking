# Claude over MCP: one recorded answer

Client: Claude Code, MCP server `chicago-health-prices` (`mcp_server/server.py` run from the
Docker image, read-only SERVE layer). Recorded 2026-12-11 after the production SERVE rebuild
(`verify_serve.sql` 24 / 24 PASS).

**Question:** Compare BCBSIL and UMR for brain MRI (70553) at Chicago providers, like for like.
Which insurer pays more, and by how much?

**Tool called:** `compare_payers` (code 70553, Chicago, professional).

**Answer (verbatim):**

> BCBSIL pays more than UMR/UnitedHealthcare for brain MRI (70553) at Chicago providers. This
> holds in every like-for-like comparison, and each comparison covers thousands of providers (no
> small samples). The size of the gap depends on the price component and network.
>
> These figures compare only providers (NPIs) that both insurers price, within the same billing
> class, price component and setting. BCBSIL is the PPO network. UMR is priced through its
> UnitedHealthcare Choice Plus networks. The "typical gap" is the median of each provider's
> BCBSIL/UMR price ratio, which is the tool's preferred measure.
>
> | Component (setting) | UMR network | Shared providers | BCBSIL median | UMR median | Typical gap | BCBSIL cheaper at |
> |---|---|---|---|---|---|---|
> | Global: whole scan plus read (office) | Choice Plus | 9,844 | $810.08 | $560.26 | BCBSIL ~32% higher | 19% of providers |
> | Global (office) | Choice Plus 8 | 4,780 | $810.08 | $680.50 | ~17% higher | 25% |
> | Professional component: radiologist's read only (facility) | Choice Plus | 9,831 | $174.74 | $153.50 | ~35% higher | 24% |
> | Professional component (facility) | Choice Plus 8 | 4,765 | $189.69 | $153.50 | ~41% higher | 25% |
>
> - Gap size: For the global office price, BCBSIL pays about $250 more at the median against
>   Choice Plus ($810 vs $560, a 45% gap on medians). Against Choice Plus 8 it pays about $130
>   more ($810 vs $681, a 19% gap).
> - Median of ratios vs ratio of medians: The two measures differ, notably on the facility read
>   (1.138 vs 1.345 for Choice Plus). The typical per-provider gap, the median of ratios, is the
>   more reliable figure.
> - Consistency: At about three-quarters of shared providers, UMR is the cheaper payer.
> - Not covered: This covers the professional claim only. The facility fee (institutional claim)
>   and technical-component rows did not come back as comparable across both insurers. I can't
>   say anything about hospital facility charges from this data.
>
> Published negotiated rates from UMR and BCBSIL Transparency in Coverage files only; not a
> patient's bill and not the whole Chicago market.

**Checks against the SERVE layer:** the Choice Plus rows match `SERVE.CROSS_PAYER` and README
§8.5 (median_of_ratios 1.323 and 1.345; BCBSIL cheaper at 18.8 % and 23.8 %). Claude separated
the price components, quoted the per-provider ratio, checked `small_sample`, and ended with the
scope caveat.
