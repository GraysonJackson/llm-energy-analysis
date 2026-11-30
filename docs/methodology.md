# Research methodology

This protocol supersedes the July scaffold methodology. It defines target research behavior; the current scripts still need the fixes in the [implementation guide](implementation_guide.md).

## Boundaries

Measure AC electricity supplied to the workstation at the wall, including CPU, GPU, RAM, storage, fans and PSU losses. Exclude displays and unrelated devices. State how the meter itself is powered and what its reading includes.

Keep unrelated workloads controlled and record background services. Hardware telemetry is diagnostic and does not replace wall measurement. Downloads and setup may be outside a request window but are recorded as separate overhead.

Meter this workstation during cloud tasks too, using the same outlet and task boundaries. Cloud client electricity includes the local harness, tool execution and local tests. Cloud API responses provide usage and latency. Provider server electricity is a separate evidence field. State whether external network energy is included when reporting a system total.

## Integration

Use UTC for traceability and monotonic time for intervals. Record meter-request send/receive times and device timestamps if available. A host midpoint timestamp is an approximation with polling-latency uncertainty.

Collect before/during/after generation. Clip the trace to the defined request interval and interpolate only between valid bracketing samples within the accepted gap policy. Do not extrapolate missing boundaries.

~~~text
E_gross_J = sum((P_i + P_i_plus_1) / 2 * delta_t_seconds)
E_gross_Wh = E_gross_J / 3600
E_gross_kWh = E_gross_J / 3_600_000
E_incremental_J = E_gross_J - idle_mean_W * request_duration_s
~~~

Preserve negative incremental values and flag baseline/uncertainty review. Unknown or invalid energy is null with a reason, not zero. Time-weighted mean power is energy divided by duration.

Approximately one-second polling is a starting setting, not a guarantee of the meter's actual update rate or accuracy. Measure timing, stale updates, gaps and uncertainty in the pilot. Short requests may require repeated batches; per-request batch averages are amortized estimates.

## Baselines and state

Measure the current workstation at the wall with no model loaded and no download in progress before the first AI measurement. Capture this before the model pulls if possible. Record at least 60 seconds and extend an unstable baseline. Save the trace and note the runtime's state and background work. For warm trials, separately measure the idle draw with that model loaded under the same conditions. Keep no-model idle, loaded-model idle, post-training idle, cold load and warm inference distinct in the run records.

Warm-up electricity and runtime are recorded as setup overhead and excluded from steady-state averages. Fixed pauses alone do not establish thermal stability. Bracket blocks with baselines where feasible and retain drift/variance.

Keep cache state explicit. A model that unloaded during cooldown is not a warm trial.

## Tokens and latency

Use runtime-reported counts, including Ollama completion metadata. Stream chunks and len(text)//4 are not valid replacements for actual token counts.

Report input/output tokens, token source, completion reason, client latency, streamed first-nonempty-answer latency, runtime decode duration and loading time separately where available. Unavailable timing is null.

Joules per generated output token and joules per total input-plus-output token are distinct metrics. Cross-model tokenizers produce different units of work; quality and energy per adequate task response are primary comparison context.

## Controls

Freeze dataset/split hashes, model revision/digest, tokenizer, template, quantization, generation parameters, context/output caps, backend, offloading, power profile and software versions.

Use seeded prompt/block randomization and distribute repetitions across sessions. The original suite starts with three repeats; pilot variance determines whether more are needed. Repeats of one prompt are not independent task samples.

GPU-only claims require verified placement. If CPU, PSU, OS and GPU change together, report a system comparison. Match unchanged components where practical.

## Quality

Execution completion is separate from adequate output. Preserve wrong answers, empty outputs, truncation, invented evidence and failed code tests. Define adequacy before collection and retain domain-specific rubrics.

For agentic coding, the local task measurement spans the entire job, including tools and tests. For each category, report pass rate and electricity per adequate result as total measured task electricity across attempts, including failures, divided by the count of adequate results. Show measurement coverage and leave the ratio unavailable if there are no adequate outcomes or energy coverage is incomplete.

Use public/synthetic data, source-aware splits and checks against exact/near-duplicate leakage. A held-out document's paraphrases must not appear in training data. Review a scoring subset with the mentor when possible.

## Training

Measure setup, optimization, validation, checkpointing, conversion and subsequent inference separately. Record successful-job and full-campaign energy, including failed jobs and hyperparameter searches. Do not double-count nested phase totals.

Compare adapters with the exact unchanged base on held-out tasks and a general-domain regression set. Record independent training seeds separately from inference repeats.

From-scratch work is a bounded small-model extension. Different architectures/tokenizers/pretraining histories prevent claims of equal-capability training comparisons.

## Cloud scenarios

A usable source specifies date, URL, workload/model context, units, input/output treatment, boundary and uncertainty. Unknown energy stays unavailable. Annual company energy or an unsourced constant is not a per-request observation.

### Source review as of November 25, 2026

The selected first-party endpoints are OpenAI Responses for `gpt-5.4-2026-03-05` and Gemini Developer API `generateContent` for `gemini-4-neon`. Their model and API documentation support identifying requests and billed usage. Server-side electricity for these exact endpoints and tasks remains unavailable in the current evidence. Recheck the two providers and independent research before the evaluation is frozen and again before publication. [GPT-5.4 documentation](https://developers.openai.com/api/docs/models/gpt-5.4) · [Gemini 4 Neon documentation](https://aistudio.google.com/docs/models/gemini-4-neon)

| Source and original value | What it supports | Limit for this study |
| --- | --- | --- |
| **0.67 Wh GPT-6.2 Sol and 0.54 Wh Claude Sonnet 5.5** for a modeled 400-input, 300-output token message, dated November 18, 2026. [Pentos method and estimates](https://www.pentos.ai/wiki/chats/energy-usage/) | Historical estimate for the earlier candidate endpoints. | Third-party estimates with assumed architecture and serving factors. The models and workloads differ from this comparison. |
| **0.31 Wh median, 0.16–0.60 Wh interquartile range**, April 2026. [Oviedo et al., *Joule*](https://www.microsoft.com/en-us/research/publication/energy-use-of-ai-inference-efficiency-pathways-and-test-time-scaling/) | Peer-reviewed bottom-up model of optimized, large-scale inference. Useful external context for short requests. The authors find substantially higher demand for some long reasoning and agentic workloads. | Cross-scenario distribution under modeled conditions. The interquartile range is specific to the paper and does not give uncertainty bounds for either endpoint. |
| **8.6–26 Wh Claude Sonnet 5.5 at high effort** for an external CursorBench coding workload, November 2026. [Projet Celsius analysis](https://projetcelsius.com/en/blog/fable-5-2-opus-5-5-energy-water/) | An example of how a multi-call coding workload can differ from a short message. | Estimated from external token usage and assumed model size inferred from price. Keep as context only. The task, agent setup and energy factors differ from ours. |
| **0.34 Wh average ChatGPT query**, June 2025. [OpenAI CEO's public statement](https://blog.samaltman.com/the-gentle-singularity/) | Historical provider statement about the consumer service. | The statement gives no measurement method or selected API model attribution. Keep as historical context only. |
| **0.24 Wh median Gemini Apps text prompt**, for May 2025 workloads. [Google technical report](https://services.google.com/fh/files/misc/measuring_the_environmental_impact_of_delivering_ai_at_google_scale.pdf) | Provider production telemetry includes accelerators, host CPU and memory, provisioned idle capacity and facility overhead. | The historical consumer model mix differs from Gemini 4 Neon API. Client devices and external networking are outside the reported boundary. |
| **MLPerf Inference Datacenter power results.** [MLCommons](https://mlcommons.org/benchmarks/inference-datacenter/) | Benchmark datasets pair throughput with whole-system AC power for specific serving configurations. Use verified power results as inputs to a bottom-up sensitivity check. | Benchmark hardware, models, workloads and latency constraints are known. The benchmark wall boundary covers the system under test. Facility overhead and production idle allocation need separate treatment. |
| **Inference energy measurements across 40 model architectures.** [Chung et al., NeurIPS 2025](https://proceedings.neurips.cc/paper_files/paper/2025/hash/9dc510e3d7b0b3b2a58ffed7a3ad6b0f-Abstract-Datasets_and_Benchmarks_Track.html) | Independent experimental evidence for sensitivity to request mix, batching and deployment settings. | Match the power boundary and hardware for the selected result before applying it to a scenario. |
| **Prefill, decode and context-sensitive energy modeling**, November 2026 preprint. [Cavagna et al.](https://arxiv.org/abs/2611.03330) | Tests a bottom-up model on 13 dense LLMs on H100 GPUs. Informs sensitivity to output length, prefix caching and context in multi-turn workloads. | Applying coefficients to proprietary deployments would require architecture and serving assumptions. Use as a model-design reference. |
| **Cache-aware accounting for coding agents**, November 2026 preprint. [Vartziotis et al.](https://arxiv.org/html/2611.20873v1) | Reconstructs fresh input, cache reads and writes, output, and delegated calls from real software-development traces. Includes a counterfactual GPT-5.4 scenario. | The GPT-5.4 row applies assumed model architecture and reference hardware coefficients to an external trace. It excludes provisioned idle and client or network energy. Use the method as a sensitivity reference. |

### Data center electricity at fleet and sector scale

- The IEA estimates that data centers used around **415 TWh globally in 2024**. Its November 2026 outlook puts the latest demand at just under **500 TWh**, with additional growth depending on the scenario. The outlook separately reports roughly **120 GW** of data center capacity. Electricity use in TWh and capacity in GW answer different questions. [IEA Energy and AI](https://www.iea.org/reports/energy-and-ai/executive-summary) · [IEA World Energy Outlook 2026, Chapter 3](https://www.iea.org/files/41082112-1153-4b16-b738-d44fb273dfd9/WorldEnergyOutlook2026.pdf)
- Berkeley Lab estimates **176 TWh** for all U.S. data centers in 2023. A 2026 study estimates **68–99 TWh** for 403 U.S. hyperscale facilities from May 2024 through April 2025 across facility-load scenarios. The different years and facility populations matter. A request-level estimate needs the energy attributable to serving the specific workload and a matching request denominator. [Berkeley Lab report](https://eta-publications.lbl.gov/sites/default/files/2024-12/lbnl-2024-united-states-data-center-energy-usage-report_1.pdf) · [Guidi et al., Nature Sustainability](https://www.nature.com/articles/s41893-026-01985-7)

Prioritize measurements tied to the exact deployed model, endpoint, task or token mix, serving tier, and accounting boundary. If a provider or independent researcher instead supplies a transparent estimate, retain its factors and uncertainty and label the result as modeled. Prefer sources that distinguish input, cached input, output and reasoning and disclose how batching, hardware and PUE are handled. Keep rejected proxies in this register with the reason for exclusion. A [recent third-party model](https://arxiv.org/abs/2609.33965) separates input and output, but bins proprietary deployments into assumed size classes. Use such models for sensitivity analysis only when their assumptions can be documented and compared with our workload.

~~~text
J_per_token_from_kWh_per_1000_tokens =
  source_value * 3_600_000 / 1000
~~~

Apply PUE only to IT-only energy that excludes facilities. Avoid multiplying whole-facility estimates again. Show low/central/high assumptions where justified and label them as scenarios.

### Cloud request accounting and bottom-up estimates

~~~text
cloud_task_Wh = measured_client_Wh + estimated_facility_Wh + estimated_external_network_Wh
facility_Wh_per_request = allocated_IT_power_W / (3600 × request_throughput_per_second) × PUE
electricity_cost_USD = electricity_Wh / 1000 × tariff_USD_per_kWh
~~~

The workstation contribution includes waiting and any browser rendering or client-side tool execution inside the measurement window. Report the workstation and facility components separately before adding them. If external network electricity is excluded, label that boundary. Keep gross and idle-adjusted client results on the same energy basis as their corresponding local comparisons.

For a bottom-up scenario, align IT power and throughput to the same achieved batch size, request mix, system and time interval. Include CPU, memory, and allocated provisioned idle if those are outside the benchmark's reported power. Use facility power usage effectiveness (PUE) once. If using token data, separate prompt prefill, cached prefixes, visible output and hidden reasoning as supported by the source. Sum each request and tool step for an agent task. Provider charges, household electricity costs and data center electricity costs are separate quantities with different rate inputs. [MLCommons power methodology](https://mlcommons.org/benchmarks/inference-datacenter/) · [Google production accounting](https://services.google.com/fh/files/misc/measuring_the_environmental_impact_of_delivering_ai_at_google_scale.pdf)

If the main result lacks credible server-side evidence, report the server value as unavailable and show a break-even threshold on paired completed tasks at comparable quality. For the same task and energy basis, `cloud_server_break_even_Wh = local_workstation_Wh - cloud_client_workstation_Wh` when other energy components are excluded. If a credible external-network estimate is included, subtract it as well. A negative result means the measured cloud client alone used more electricity for that pair. Report coverage, meter uncertainty and gross versus baseline-subtracted thresholds separately. Never apply a short-message figure to every step of an agent task. Report the measured local client and any estimated facility components separately before showing their scenario sum.

The campaign caps are $5 USD for OpenAI and $10 USD for Gemini, including pilots, probes, paid retries and evaluators. Standard short-context text prices checked November 25, 2026 are $2.50 per million input tokens for GPT-5.4 and $3.00 for Gemini 4 Neon. Both charge $15 per million output tokens, including billed reasoning. Reserve conservatively at standard rates before requesting a call. Reconcile against reported usage and retain the reservation when billing is uncertain. Record actual post-incentive charges separately from list-price cost. The OpenAI incentive may cover eligible shared traffic, subject to the project's enrollment and remaining daily quota. Cover every task once on both services first. Schedule any repeats on the same preregistered, category-balanced subset within the caps. [OpenAI pricing](https://developers.openai.com/api/docs/models/gpt-5.4) · [OpenAI incentive](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai) · [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-4-neon)

## Consumer browser comparison

Measure regular signed-in ChatGPT and Gemini chats on each product's free and paid plans and one local browser condition with streaming GPT-OSS 20B through Ollama. Collect two separate sessions per condition. Use the default cloud model or mode shown at the start, and record the plan, displayed model label, any fallback or rate-limit message, browser version and date. A displayed mode identifies the consumer condition even when the underlying model revision is unavailable.

Use the frozen 14-prompt matched panel from the API follow-up, plus the same two-turn email revision in each browser session. Reuse the order for all products within each repetition. Start single-turn prompts in fresh chats. Capture response completion, latency and Shelly traces on the same PC. Operator hotkeys mark immediately before submission and at visible completion. The latency includes operator reaction time. Retain failed and rate-limited attempts. Keep insufficiently sampled windows missing. Continuous session energy includes manual tab switching, response copying and time between prompts and has a different boundary from request energy.

Record the Shelly transport and preserve unavailable readings. The first browser session used one HTTP request per sample. Polling is also available over persistent WebSocket. Buffered mode samples on the plug once per second and fetches pages from a three-minute RAM buffer. It uses low-latency clock observations bracketing the measurement to align device uptime with PC monotonic timestamps. It saves the raw timestamps and alignment model, checks intermediate timing, and checks power coverage with a guard around both interval edges. Keep the same coverage threshold and leave idle adjustment unavailable after a failed baseline. The structured-extraction grade uses the captured text. A secondary browser-copy sensitivity check removes the observed escaped-line format and runs the same strict JSON checker. Preserve the capture, primary grade and secondary verdict separately. [Shelly RPC channels](https://shelly-api-docs.shelly.cloud/gen2/General/RPCChannels/)

Record the account's usual privacy settings before setting up the measured session. Keep optional personalization, browser extensions and connected services out of the matched panel where practical, and document any built-in behavior that remains. Record network destinations in a separate observation session with the same synthetic activity so capture tooling stays outside the energy window. Keep destination domains and timing without collecting prompt bodies, headers, cookies, account identifiers or full URLs.

Use **$0.1287/kWh**, the final 2025 EIA Arkansas residential average, for local inference and the workstation portion of cloud sessions. The 2026 year-to-date preliminary average through September, **$0.1385/kWh**, is a sensitivity case. Use the final 2025 industrial averages for Arkansas, the U.S., and California (**$0.0669**, **$0.0851**, **$0.2096** per kWh) as illustrative lower, central and upper tariff scenarios. The serving location and provider's actual electricity contract are unavailable. Report subscription prices, API costs and incentives separately. Include external network electricity as a labeled sensitivity case where the evidence supports it. [EIA final 2025 state rates](https://www.eia.gov/electricity/Annual/secrev-map.php) · [EIA 2026 year-to-date rates](https://www.eia.gov/electricity/monthly/epm_table_grapher.php?t=table_5_06_b)

## Analysis and claims

Select explicit runs and verify compatibility rather than choosing latest files independently. Retain counts for attempts, completed, valid, adequate and excluded outputs, with reasons.

Report paired task differences, means/medians, variation, quality and failure rates. Cluster uncertainty estimates by independent prompts/source groups as appropriate. Record method/sample sizes and avoid broad claims from small pilots.

Measure operational electricity. Lifecycle carbon, water use, universal environmental superiority and a causal energy price for privacy are outside what these observations alone establish.

## References

- [Ollama generation](https://docs.ollama.com/api/generate)
- [Shelly Switch API](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Switch/)
- [Shelly Plug US Gen4](https://kb.shelly.cloud/knowledge-base/shelly-plug-us-gen4)
- [Inference energy research](https://arxiv.org/abs/2311.16863)

Checked October 16, 2026. Verify actual device/firmware performance; no unsupported absolute meter-accuracy claim is assumed.
