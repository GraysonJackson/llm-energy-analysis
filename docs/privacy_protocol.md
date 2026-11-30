# Privacy and local control protocol

Protocol first drafted October 16, 2026. Provider documentation reviewed November 27, 2026. The Ollama firewall check is recorded. API and consumer account settings still need verification.

## Question and hypothesis

What happens to prompts, outputs and related data when the same task runs on this workstation or through one of the two cloud providers?

The student expects smaller local models may be sufficient for many everyday tasks and may use less electricity than some cloud scenarios. This is a hypothesis. A data center serves many users; its total electricity does not establish electricity per useful answer.

The working application title is **Energy and Privacy Tradeoffs in Local Language Models**. Privacy remains a central cybersecurity motivation.

## Protected content and boundary

Document prompts, supplied task documents, generated responses, logs, caches, model artifacts and adapters. Record where each is processed and stored, who can access it and when it is removed. Use public or authored synthetic data for this study. Do not bring employer documents or real forensic case material into the benchmark.

Local control concerns where content goes. It does not establish that all local dependencies, users or services are secure.

## Verification sequence

1. Inventory the runtime, wrappers, plugins, local service bindings, telemetry settings and any fallback endpoints.
2. Download models and dependencies before the defined offline test. Freeze revisions and hashes.
3. Configure the local service for the intended local interface; avoid an unnecessarily exposed network listener.
4. Disable cloud fallback. Verify failures remain local instead of silently routing content to a provider.
5. Map the network boundary. A LAN-connected meter may remain available while external network access is blocked.
6. Run a fixed functional workload with external access blocked. Save settings, time window, expected connections and outcomes.
7. Where permitted, inspect necessary connection metadata for unexpected egress during that window. Restrict observation to this workstation and avoid collecting others' traffic.
8. Record attempted and successful connections separately. A blocked attempt is evidence of attempted egress, not absence of attempts.
9. Examine response/log/cache paths and the public export for prompts, secrets, identifiers and private paths.
10. Run deliberate cloud comparisons separately using only the approved public/synthetic tasks.

The [offline inference check](setup_guide.md#offline-inference-and-repeat-measurements) supports two conditions. The disconnected-workstation mode records whether the models answer while Windows reports no active physical adapters or default routes. The app-isolated mode records whether Ollama answers with temporary outbound blocks applied to its installed executables while loopback stays available. Report the observed condition as such. The app-isolated result covers the scoped executables. It cannot establish what system services attempted as a result of inference. Separate packet or connection monitoring is needed to assess attempted egress under step 7.

Do not publish credentials, raw captures, account details, private paths, addresses or workstation location.

## Provider policy review

The main comparison uses the first-party APIs. For each request record which data classes the harness sends, including prompt text, conversation context, tool definitions and selected file or command results. The dedicated coordinator makes provider calls while agent workspaces run with networking disabled. A cloud agent's tests can execute locally while their output is sent to a provider in the next request. Record that transfer as part of the cloud task.

| Endpoint | Provider policy snapshot | What to verify before the study |
| --- | --- | --- |
| OpenAI Responses, `gpt-5.4-2026-03-05` | By default, API content is excluded from training. The researcher reports opting into API input and output sharing for complimentary tokens. Under the opt-in, OpenAI may use shared content for model improvement. Standard abuse-monitoring logs may contain content and derived metadata and are generally retained up to 30 days, subject to exceptions. [OpenAI API data controls](https://developers.openai.com/api/docs/guides/your-data) · [Data-sharing incentive](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai) | Confirm the key is scoped to the intended project, and record whether sharing applies to it. Use only public or synthetic content cleared for sharing. Use foreground Responses with `store: false` for response retrieval. Treat application state, abuse monitoring and training opt-in as separate controls. |
| Gemini Developer API `generateContent`, `gemini-4-neon` | Google's Paid Services terms exclude prompts and responses from product improvement. Google documents limited retention for abuse monitoring and required disclosures. AI Studio project logs are a separate feature. Google says `generateContent` logging defaults on for projects created on or after October 26, 2026, with configurable retention of 7, 14, 28 or 55 days. Explicitly contributed datasets are eligible for product improvement and model training. [Gemini API Paid Services terms](https://aistudio.google.com/docs/terms#paid-services) · [AI Studio logging and sharing](https://aistudio.google.com/docs/logs-policy) | Verify the Cloud project's billing tier and `generateContent` logging setting, optional dataset contributions, and retention. Record cached tokens and actual tool use from the saved attempts where reported. [Logs settings guide](https://aistudio.google.com/docs/logs-datasets#configure-logging) |

Save dated sources and record policy revisions, applicable account and region, configured controls, declared purposes, retention exceptions and any evidence of actual data transfers. Distinguish content, account/usage metadata and derived logs. Label each finding as a provider statement, an observed request or local behavior, or an unresolved question. Observing what we send cannot verify deletion on provider systems.

### Collect account evidence

- In the OpenAI organization, capture whether API input and output sharing is enabled for the benchmark project and whether complimentary daily tokens show as enrolled. Filter Usage to that project and the benchmark dates. Record input and output usage, any data-sharing incentive service tier, and the Costs view. The organization Usage and Costs API uses an admin key. Dashboard exports are sufficient. [Data controls](https://platform.openai.com/settings/organization/data-controls/sharing) · [Usage and Costs](https://platform.openai.com/usage) · [Incentive policy](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai) · [OpenAI CLI authentication](https://developers.openai.com/api/reference/cli)
- In Google AI Studio, match the benchmark key to its project by its name or masked identifier. Record the project's tier, request usage, `generateContent` logging and retention, and whether any benchmark logs were shared. Record charges and credits filtered to that project in Cloud Billing. AI Studio shows prepaid balances. [Projects](https://aistudio.google.com/projects) · [Usage](https://aistudio.google.com/usage) · [Logs](https://aistudio.google.com/logs) · [Cloud Billing](https://console.cloud.google.com/billing) · [Billing guide](https://aistudio.google.com/docs/billing)
- Save redacted settings screenshots and totals or filtered exports. Include the capture date, time zone, benchmark date range and which project the record covers. Omit keys, emails, account identifiers and payment information.

## Records

For every check retain: check ID, run/condition ID, timestamp, software/config hashes, intended boundary, evidence reference, observed result, limitations and reviewer status.

Possible results are pass, fail, unavailable and not tested. Missing evidence is not a pass. A local generation success and an egress check are separate observations.

## Claims

A supported claim could describe a particular runtime completing selected tasks while external access was blocked, with processing and outputs kept on the configured machine under that tested setup.

Do not claim an air gap, universal confidentiality, immunity to malicious software or an independent security certification. Logs, dependencies, exposed services and later configuration changes remain relevant risks.

Compare electricity at matched answer adequacy. Do not fabricate a numerical privacy score or attribute an energy difference between different models solely to privacy.

## Current comparison setup

The paired task suite and RTX 5060 Ti workstation are documented in the [research plan](research_plan.md). Keep any previous RTX 3070 measurements labeled as a historical hardware condition.

See [implementation guide](implementation_guide.md), [methodology](methodology.md) and [datasets](datasets_and_evaluation.md).

## Appendix: Consumer ChatGPT and Gemini

Use these comparisons to explain what changes when someone uses the consumer chat interface. The existing measured benchmark uses APIs. The Gemini browser condition uses regular chats. Track consumer notices, observed account settings and any browser measurements as distinct evidence. Record the plan, region and settings visible at capture. Include the consumer findings in the main discussion and use this appendix for control details and citations.

| Consumer service | Data and controls to document |
| --- | --- |
| ChatGPT | OpenAI's U.S. consumer policy covers prompts and uploads, account information, browser and usage data, and general location inferred from information such as IP address. The policy excludes content handled on behalf of API business customers, which follows customer agreements. In personal accounts, **Settings → Data controls → Improve the model for everyone** controls use of eligible chat content for training. Regular chats remain in history when that switch is off. Record personalization and connected services separately. [U.S. privacy policy](https://openai.com/policies/us-privacy-policy/) · [Data controls](https://help.openai.com/en/articles/7730893-data-controls-in-chatgpt) |
| Gemini | The November 24, 2026 U.S. notice covers chat content and uploads, connected app data, and account, device and usage information. With **History** on, regular chats are saved, the documented auto-delete default is 18 months, and Google says it uses future chats to train generative AI models. Reviewed chats may be retained for up to three years after separation from the account. With History off, regular chats are still retained for around two months, and Google says it excludes future chats from generative AI training when the user does not submit feedback. Safety review, feedback and connected apps have additional rules. [Gemini Apps Privacy Hub](https://support.google.com/gemini/answer/13594961?hl=en) · [Manage Gemini History](https://support.google.com/gemini/answer/13278892) |
