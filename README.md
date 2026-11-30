# LLM Energy Analysis

The working application title is **Energy and Privacy Tradeoffs in Local Language Models**. Privacy and local control are central cybersecurity questions.

This project investigates how model size, quantization, hardware configuration, and task-specific training affect the electricity required to produce useful local AI responses. It compares measured workstation energy with clearly identified cloud energy estimates or scenarios. Local inference is not assumed to be more efficient, and local hosting alone is not a security guarantee.

Grayson Jackson is the student researcher at the University of Arkansas at Little Rock. Rebecca Passmore is the faculty mentor. A $1,000 Signature Experience Grant has been awarded and remains unspent as of October 16, 2026. The expanded SURF application and equipment allocation are being prepared; they are not an awarded SURF budget.

## Start here

| Document | Contents |
| --- | --- |
| [Documentation index](docs/README.md) | Reading order and document authority |
| [Research plan](docs/research_plan.md) | Questions, stages, four task areas and milestones |
| [Implementation guide](docs/implementation_guide.md) | Detailed build order, contracts, experiments, validation and acceptance criteria |
| [Privacy protocol](docs/privacy_protocol.md) | Data handling, blocked-network tests, evidence and bounded claims |
| [Methodology](docs/methodology.md) | Measurement boundaries, calculations, controls and interpretation |
| [Datasets and evaluation](docs/datasets_and_evaluation.md) | Data preparation, held-out splits, scoring and examples |
| [Hardware and funding](docs/hardware_and_funding.md) | Existing equipment, AMD target, conditional allocations and purchasing decisions |
| [SURF preparation](docs/surf_preparation.md) | Public-safe application status and outstanding decisions |
| [Setup guide](docs/setup_guide.md) | Workstation setup, benchmark commands and saved reports |
| [Legacy API reference](docs/api_documentation.md) | Existing interfaces, with corrections and limitations at the top |

## Research stages

1. Validate measurement and reproduce a small inference pilot.
2. Complete the original two-model, two-quantization, 20-prompt core benchmark: 240 local trials at three repetitions.
3. Extend to coding, general questions, technical document questions and synthetic digital forensics, in that priority order. The proposed 40-prompt suite has 480 local trials and is versioned separately.
4. Compare larger existing models that actually fit the upgraded system.
5. Pilot LoRA/QLoRA fine-tuning across all four task areas, measuring training cost and subsequent inference behavior.
6. Investigate a small language model trained from scratch as an exploratory extension.
7. Compare local latency, usage and quality with up to two cloud endpoints. Cloud server electricity remains an estimate or scenario.

The larger training and hardware experiments are proposed work. The original RTX 3070 setup is historical. The installed RTX 5060 Ti is the current measurement workstation.

## Hardware

| Component | Current pilot setup |
| --- | --- |
| GPU | NVIDIA GeForce RTX 5060 Ti, 16 GB |
| CPU | Existing Ryzen 5 5600G, 6 cores and 12 threads. No CPU purchase. |
| RAM | 32 GB |
| Meter | Shelly smart plug installed and used for idle, local inference and cloud client measurements. |

The [hardware record](docs/hardware_and_funding.md) distinguishes this workstation from earlier SURF funding scenarios. The [setup guide](docs/setup_guide.md#first-check-on-the-installed-workstation) has the first commands to run.

## Current implementation status

The current benchmark saves per-attempt outputs and native usage, workstation power traces, quality grades and budget records in local run folders. The five-model comparison has local and cloud observations across direct, receipt and agent tasks. A separate Ollama firewall check completed with Ethernet connected. Raw run artifacts are kept outside Git.

The [remaining workstation checks](docs/setup_guide.md#run-the-remaining-workstation-checks) cover repeat measurements, cold and warm behavior, and bounded synthetic training. Cloud server electricity and account-level privacy and billing are separate evidence.

The [consumer browser study](docs/setup_guide.md#consumer-browser-study) compares free and paid browser experiences and a local Ollama browser condition with the same prompts and workstation meter.

## Install benchmark dependencies

From the repository root:

~~~bash
python -m venv .venv
~~~

Activate with `source .venv/bin/activate` on Linux or `.venv\Scripts\Activate.ps1` in PowerShell, then:

~~~bash
python -m pip install -r requirements.txt
python -m compileall -q src reports
~~~

These commands install dependencies and check Python syntax. Follow the setup guide before collecting measurements or sending paid requests. The legacy runner and dashboard are kept for historical reference.

## Schedule and outputs

- Proposed SURF period: January 1 through December 1, 2027; eight active hours weekly during spring, summer and fall, with automated runtime tracked separately.
- Initial SEG findings: spring 2027 Expo. Published date April 16; registration closes March 19.
- Complete SURF work/reporting within the approved period, proposed to end December 1, 2027.
- Intended follow-up: spring 2028 Expo, details pending. This does not extend the 2027 funding period.

Outputs include traceable measurements, response-quality evaluation, analysis scripts, uncertainty statements and presentations. Failed configurations and negative findings remain part of the record.

## Research records

Commit code, public documentation, synthetic fixtures and approved summaries. Keep credentials, signed forms, transcripts, recommendation letters, private contact records, large model weights and raw run artifacts outside Git. Review licenses before publishing datasets or adapters.

The repository does not currently declare a software license. An academic-purpose statement is not a substitute for choosing one.
