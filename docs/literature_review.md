# Literature Review

## 1. Introduction

This review examines the research that underpins the architecture of SafeResolve, a system for resolving incidents in
a dbt data pipeline on Snowflake using small, locally hosted language models
([SafeResolve_architecture.md](SafeResolve_architecture.md)). The central question of the project is whether such
incidents can be diagnosed and repaired reliably and at minimal cost by a small language model, in place of a large
hosted one, when the model is supported by deterministic checks, purpose-built memory and human oversight.

The review is organised by theme rather than by paper. Each theme corresponds to a part of the implemented
architecture: the choice of small local models (Section 3), language-model-based root cause analysis for detection
and diagnosis (Section 4), external verification of model output (Section 5), constraining agent actions and context
(Section 6), memory for language agents (Section 7), human oversight (Section 8), and evaluation through fault
injection (Section 9). Section 10 synthesises the findings and identifies the gap that SafeResolve addresses.

## 2. Review method

Sources were selected from peer-reviewed venues in systems, databases, software engineering and machine learning
(EuroSys, CIKM, PVLDB, FSE, ICML, ICLR, TMLR, IEEE Software), supplemented by two authoritative white papers (NIST and
NVIDIA Research) and one widely cited preprint on agent security. Inclusion required that a source (a) be directly
relevant to a component of the implemented system, and (b) be verifiable against its publisher or official preprint
record. Works whose venue or content could not be confirmed were excluded. Five works form the core of the review,
because each underpins a principal design decision: Chen et al. (2024), Wang et al. (2024), Kambhampati et al. (2024),
Sumers et al. (2024) and Belcak et al. (2025). For each core claim, later work was then searched for both supporting
and contrasting findings, so that every theme reports the limits of the evidence as well as its support.

## 3. Small language models for agentic operations

Most work on language-model agents for operations assumes a large hosted model. Belcak et al. (2025) challenge this
assumption, arguing that small language models, which they define as models below roughly ten billion parameters, are
sufficiently capable, inherently more suitable and necessarily more economical for many agentic workloads, because
such workloads decompose into narrow, repetitive subtasks. Their position supports two decisions in SafeResolve: the
use of models in the 7–8 billion parameter range (Qwen3 8B and Qwen2.5-Coder 7B), and the assignment of each model to
the subtask it suits (diagnosis versus code-oriented planning).

Practical evidence for local deployment comes from Wang et al. (2024), whose RCAgent performs root cause analysis on
an internally deployed model rather than a hosted GPT model, motivated in part by keeping operational data within the
organisation. SafeResolve adopts the same motivation at a smaller scale: both models run on a single consumer GPU, so
no incident data leaves the machine and no per-call cost is incurred.

Peer-reviewed evidence is consistent with this position but qualifies it. In a large study of open-source models
below ten billion parameters, Wang (2026) finds that agent paradigms such as tool use and multi-agent collaboration
compensate substantially for the limited knowledge and reasoning of small models, while confirming that those
limitations remain. This qualification shapes SafeResolve's design: each small model is given a narrow task, a small
number of tool calls and a fixed output format, and the work is divided between two agents rather than left to long,
open-ended chains of tool use.

## 4. Language-model-based root cause analysis

Chen et al. (2024) present RCACopilot, deployed at Microsoft, in which code-driven handlers collect diagnostic data
for an incident and a language model then predicts the root cause category and explains it. Evaluated on a year of
production incidents, the approach reached root-cause accuracy of up to 0.766. The separation of deterministic data
collection from model reasoning is reflected directly in SafeResolve, where a model-free detection stage reads the
pipeline run's sealed archive, verifies the integrity of every artifact, identifies the root failing node and builds a
bounded evidence bundle before any model is involved.

For silent errors, runs that complete but produce incorrect business figures, detection relies on comparing current
metrics with a baseline of earlier healthy runs. Leys et al. (2013) show that outlier detection based on the median
and the median absolute deviation is more robust than the conventional mean and standard deviation, because it is not
distorted by the outliers it seeks to find. SafeResolve's vital checks use this robust z-score.

Interactive, tool-using diagnosis builds on ReAct (Yao et al., 2023), which interleaves reasoning steps with actions
that gather information. Roy et al. (2024) evaluate a ReAct agent on production incidents and find it competitive
with strong retrieval and reasoning baselines while achieving markedly higher factual accuracy, and Wang et al. (2024)
report that a tool-augmented agent outperforms a plain ReAct baseline once context management and stabilisation are
added. In the database domain, Zhou et al. (2024) show that a language-model system equipped with extracted domain
knowledge and a search over candidate root causes outperforms both traditional methods and an unaided GPT-4.
SafeResolve's Diagnosis agent follows this line: it reasons over a curated context with a small set of read-only
tools, and a subsequent investigation stage examines up to three candidate causes rather than accepting a single
answer.

The reliability of language-model root cause analysis is, however, contested. D. Zhang et al. (2024) report that the
usefulness of such assistants to on-call engineers is limited by unstable accuracy and by hallucinations that are
difficult to distinguish from correct answers, and they propose confidence estimation in response. Riddell et al.
(2026), evaluating six open-source models on 48,000 simulated failure scenarios, catalogue sixteen recurring reasoning
failures in multi-hop root cause analysis. These findings do not argue against using language models for diagnosis,
but they show that an unverified answer cannot be trusted, which motivates the verification stages described in
Section 5.

## 5. External verification of model output

A recurring finding is that language models are unreliable judges of their own output. Kambhampati et al. (2024)
argue that autoregressive models cannot plan or self-verify on their own, but can serve as candidate generators within
an "LLM-Modulo" framework in which external, sound verifiers and humans check each candidate. This position provides
the principal rationale for SafeResolve's governing rule, that the model proposes and code decides.

Empirical studies support this position. Huang et al. (2024) find that language models cannot reliably correct their
own reasoning without external feedback, and Y. Zhang et al. (2024) show specifically that small language models, of
13 billion parameters or fewer, need strong external verifiers in order to self-correct. Because SafeResolve relies
on models of 7–8 billion parameters, this finding applies to it directly.

The principle is realised at several points. A validator checks every diagnosis against facts that code can establish
(that the cited evidence exists, that the root node belongs to the run, and that a code fault coincides with changed
SQL). An investigation stage tests the proposed cause against the incident's own data in a disposable clone, with the
pass condition evaluated by code rather than by the model. Finally, a policy gate checks every repair plan before it is
shown to a person. Each of these components acts as an external verifier in the sense of Kambhampati et al. (2024).

## 6. Constraining agent actions and context

Agents that process untrusted input, such as logs and data samples, are exposed to prompt injection. Beurer-Kellner et
al. (2025) propose design patterns that make an agent resistant by construction rather than by detection, including
restricting the agent to a fixed set of permitted actions (the action-selector pattern), fixing the plan before
untrusted data can influence it (plan-then-execute), and minimising the context the model receives. These patterns
correspond closely to three SafeResolve mechanisms: the Repair agent may select only actions from a fixed fix menu,
enforced through a constrained output schema; a policy gate rejects any plan containing free-form SQL or shell text or
referring to production; and a deterministic context builder assembles a short, budgeted prompt from which secrets and
evaluation answers are removed.

The case for constraining the architecture rather than detecting attacks is reinforced by Zhan et al. (2025), who
bypass all eight detection-based defences they evaluate against indirect prompt injection, using adaptive attacks
that succeed more than half the time. A system that depends on recognising malicious input is therefore fragile,
whereas one in which untrusted input cannot change the set of permitted actions is not exposed in the same way.

Wang et al. (2024) likewise identify context management as necessary for reliable tool-augmented agents. Whereas their
system manages context adaptively during the agent's run, SafeResolve builds the context deterministically before the
call, so that the same incident always yields the same prompt, a property valuable for reproducible evaluation.

## 7. Memory for language agents

Sumers et al. (2024) propose the Cognitive Architectures for Language Agents (CoALA) framework, which distinguishes a
working memory from long-term memory and describes learning as the process of turning experience into stored
knowledge that can later be retrieved into working memory. Within this framework, SafeResolve's lessons are semantic
memory learned from experience: each approved incident is generalised by code, with identifiers and dates removed,
into a statement of the fault, the approved remedy and the reviewer's reason, and is retrieved by similarity of
structured features for later incidents. Curated fix knowledge, written by hand, is a second form of semantic memory.

The value of drawing on past incidents is supported empirically by Chen et al. (2024), who report that retrieving
similar historical incidents as examples improves language-model root cause analysis. SafeResolve differs from that
work in two respects: memory is written only after a human decision, and an incident never retrieves knowledge derived
from itself, which avoids circular evidence.

Experience memory also carries a documented risk. Tang et al. (2026) find that retrieved memories can mislead an
agent even when they are correctly stored and retrieved, most strongly when only part of the past evidence carries
over to the current task, which is precisely the situation of an incident that is similar but not identical to a past
one. SafeResolve mitigates, but does not eliminate, this risk: lessons are retrieved only above a similarity
threshold, at most three are shown, they are presented as reference material rather than evidence, and the validator
and policy gate still check every output.

## 8. Human oversight

The Artificial Intelligence Risk Management Framework (National Institute of Standards and Technology [NIST], 2023)
calls for human oversight, accountability and documented decision processes where AI informs consequential actions.
Kambhampati et al. (2024) also include humans among the verifiers of model output, and Chen et al. (2024) pair
predictions with explanatory narratives for on-call engineers. SafeResolve applies these principles by never applying
a fix automatically: each incident concludes with a card and a step-by-step runbook, and a named person approves or
rejects the plan with a stated reason, which is recorded and, on approval, becomes a lesson.

Human presence alone, however, does not guarantee good decisions. Klingbeil et al. (2024) show experimentally that
people over-rely on advice they know to be generated by AI, to their own detriment, and Sele and Chugunova (2024) find
that placing a human in the loop increased the uptake of algorithmic recommendations while decreasing the accuracy of
the resulting decisions. SafeResolve therefore aims to support the reviewer rather than merely to require approval:
the card presents the cited evidence, the investigation's result and the exact changed lines, and every decision must
state a reason. Whether these measures are sufficient is a question for the human evaluation.

## 9. Evaluation through fault injection

Real incidents are infrequent and their true causes are often uncertain, which complicates evaluation. Basiri et al.
(2016) establish chaos engineering, the deliberate injection of faults into production-like systems, as a disciplined
method for learning how systems behave under failure. SafeResolve adapts this practice to data pipelines: known faults
of four classes (code, source, data and system) are planted in the real pipeline, the pipeline is executed on
Snowflake so that failures and artifacts are genuine, and the correct answers are held in a store that the resolving
system cannot access. Evaluation on real incidents with known outcomes follows the practice of Chen et al. (2024) and
Roy et al. (2024).

## 10. Synthesis and research gap

| Component | Supporting literature | SafeResolve's contribution |
| --- | --- | --- |
| Small local models | Belcak et al. (2025); Wang et al. (2024) | two task-specific models below 10B parameters on one consumer GPU |
| Detection | Chen et al. (2024); Leys et al. (2013) | model-free detection with artifact integrity checks and robust baselines |
| Diagnosis | Yao et al. (2023); Roy et al. (2024); Zhou et al. (2024) | a tool-limited agent that never sees past fixes |
| Validation and investigation | Kambhampati et al. (2024); Zhou et al. (2024) | code-judged checks on a disposable clone of the incident data |
| Repair and policy gate | Beurer-Kellner et al. (2025); Kambhampati et al. (2024) | menu-only plans, gate-checked, never executed automatically |
| Context | Wang et al. (2024); Beurer-Kellner et al. (2025) | deterministic, budgeted, leak-guarded prompts |
| Memory | Sumers et al. (2024); Chen et al. (2024) | lessons generalised from human-approved runs, retrieved by similarity |
| Human oversight | NIST (2023); Kambhampati et al. (2024) | approval with a recorded reason before any change |
| Evaluation | Basiri et al. (2016); Chen et al. (2024) | planted pipeline faults with hidden ground truth |

The reviewed work establishes that language models can assist root cause analysis (Chen et al., 2024; Roy et al.,
2024; Wang et al., 2024; Zhou et al., 2024), that their output requires external verification (Kambhampati et al.,
2024), and that small models may suffice for narrow agentic tasks (Belcak et al., 2025). However, the systems studied
target cloud services and databases, rely predominantly on large models, and do not combine small local models with
layered deterministic verification and human-gated memory. Data-pipeline incidents, including silent errors that
produce incorrect figures without a failure, receive little attention. The literature also identifies limits that any
such system must address: unstable accuracy and recurring reasoning failures in root cause analysis (D. Zhang et al.,
2024; Riddell et al., 2026), the fragility of detection-based defences against prompt injection (Zhan et al., 2025),
the risk that partially matching memories mislead (Tang et al., 2026), and human over-reliance on AI advice (Klingbeil
et al., 2024; Sele & Chugunova, 2024). SafeResolve addresses this gap by applying
small local models to data-pipeline incidents within a verification-first architecture, and by evaluating the
approach on injected faults with hidden ground truth.

## 11. Conclusion

The literature supports each principal decision in SafeResolve's architecture: separating deterministic data
collection from model reasoning, constraining the model to tools and actions chosen in advance, verifying its output
externally, retaining human authority over every change, and accumulating knowledge from approved experience. Its
distinctive contribution lies in combining these elements around small local models for data-pipeline incidents.

## References

Basiri, A., Behnam, N., de Rooij, R., Hochstein, L., Kosewski, L., Reynolds, J., & Rosenthal, C. (2016). Chaos
engineering. *IEEE Software, 33*(3), 35–41. https://doi.org/10.1109/MS.2016.60

Belcak, P., Heinrich, G., Diao, S., Fu, Y., Dong, X., Muralidharan, S., Lin, Y. C., & Molchanov, P. (2025). *Small
language models are the future of agentic AI* [White paper, NVIDIA Research]. arXiv.
https://doi.org/10.48550/arXiv.2506.02153

Beurer-Kellner, L., Buesser, B., Creţu, A.-M., Debenedetti, E., Dobos, D., Fabian, D., Fischer, M., Froelicher, D.,
Grosse, K., Naeff, D., Ozoani, E., Paverd, A., Tramèr, F., & Volhejn, V. (2025). *Design patterns for securing LLM
agents against prompt injections* [Preprint]. arXiv. https://doi.org/10.48550/arXiv.2506.08837

Chen, Y., Xie, H., Ma, M., Kang, Y., Gao, X., Shi, L., Cao, Y., Gao, X., Fan, H., Wen, M., Zeng, J., Ghosh, S., Zhang,
X., Zhang, C., Lin, Q., Rajmohan, S., Zhang, D., & Xu, T. (2024). Automatic root cause analysis via large language
models for cloud incidents. In *Proceedings of the Nineteenth European Conference on Computer Systems (EuroSys '24)*.
ACM. https://doi.org/10.1145/3627703.3629553

Huang, J., Chen, X., Mishra, S. R., Zheng, H., Yu, A. W., Song, X., & Zhou, D. (2024). Large language models cannot
self-correct reasoning yet. In *International Conference on Learning Representations (ICLR 2024)*.
https://doi.org/10.48550/arXiv.2310.01798

Kambhampati, S., Valmeekam, K., Guan, L., Verma, M., Stechly, K., Bhambri, S., Saldyt, L., & Murthy, A. (2024).
Position: LLMs can't plan, but can help planning in LLM-modulo frameworks. In *Proceedings of the 41st International
Conference on Machine Learning* (PMLR 235, pp. 22895–22907). https://proceedings.mlr.press/v235/kambhampati24a.html

Klingbeil, A., Grützner, C., & Schreck, P. (2024). Trust and reliance on AI: An experimental study on the extent and
costs of overreliance on AI. *Computers in Human Behavior, 160*, Article 108352.
https://doi.org/10.1016/j.chb.2024.108352

Leys, C., Ley, C., Klein, O., Bernard, P., & Licata, L. (2013). Detecting outliers: Do not use standard deviation
around the mean, use absolute deviation around the median. *Journal of Experimental Social Psychology, 49*(4),
764–766. https://doi.org/10.1016/j.jesp.2013.03.013

National Institute of Standards and Technology. (2023). *Artificial intelligence risk management framework (AI RMF
1.0)* (NIST AI 100-1). https://doi.org/10.6028/NIST.AI.100-1

Riddell, E., Riddell, J., Sun, G., Antkiewicz, M., & Czarnecki, K. (2026). *Stalled, biased, and confused: Uncovering
reasoning failures in LLMs for cloud-based root cause analysis* [Conference paper] (pp. 172–183). ACM.
https://doi.org/10.1145/3793655.3793732

Roy, D., Zhang, X., Bhave, R., Bansal, C., Las-Casas, P., Fonseca, R., & Rajmohan, S. (2024). Exploring LLM-based
agents for root cause analysis. In *Companion Proceedings of the 32nd ACM International Conference on the Foundations
of Software Engineering (FSE 2024)*. ACM. https://doi.org/10.1145/3663529.3663841

Sele, D., & Chugunova, M. (2024). Putting a human in the loop: Increasing uptake, but decreasing accuracy of automated
decision-making. *PLOS ONE, 19*(2), Article e0298037. https://doi.org/10.1371/journal.pone.0298037

Sumers, T. R., Yao, S., Narasimhan, K., & Griffiths, T. L. (2024). Cognitive architectures for language agents.
*Transactions on Machine Learning Research*. https://openreview.net/forum?id=1i6ZCvflQJ

Tang, L., Meng, Y., Auradkar, N., Ye, M., Zhang, D., & Xi, Z. (2026). *Understanding and mitigating inference-time
overreliance using agentic memory* [Preprint]. arXiv. https://doi.org/10.48550/arXiv.2610.07311

Wang, X. (2026). Rethinking scale: Deployment trade-offs of small language models under agent paradigms. In
*Proceedings of the Annual Meeting of the Association for Computational Linguistics: Industry Track (ACL 2026)*
(pp. 1795–1807). https://doi.org/10.18653/v1/2026.acl-industry.123

Wang, Z., Liu, Z., Zhang, Y., Zhong, A., Wang, J., Yin, F., Fan, L., Wu, L., & Wen, Q. (2024). RCAgent: Cloud root
cause analysis by autonomous agents with tool-augmented large language models. In *Proceedings of the 33rd ACM
International Conference on Information and Knowledge Management (CIKM '24)*. ACM.
https://doi.org/10.1145/3627673.3680016

Yao, S., Zhao, J., Yu, D., Du, N., Shafran, I., Narasimhan, K., & Cao, Y. (2023). ReAct: Synergizing reasoning and
acting in language models. In *International Conference on Learning Representations (ICLR 2023)*.
https://doi.org/10.48550/arXiv.2210.03629

Zhan, Q., Fang, R., Panchal, H. S., & Kang, D. (2025). Adaptive attacks break defenses against indirect prompt
injection attacks on LLM agents. In *Findings of the Association for Computational Linguistics: NAACL 2025*
(pp. 7101–7117). https://doi.org/10.18653/v1/2025.findings-naacl.395

Zhang, D., Zhang, X., Bansal, C., Las-Casas, P., Fonseca, R., & Rajmohan, S. (2024). LM-PACE: Confidence estimation
by large language models for effective root causing of cloud incidents. In *Companion Proceedings of the 32nd ACM
International Conference on the Foundations of Software Engineering (FSE 2024)* (pp. 388–398). ACM.
https://doi.org/10.1145/3663529.3663858

Zhang, Y., Khalifa, M., Logeswaran, L., Kim, J., Lee, M., Lee, H., & Wang, L. (2024). Small language models need
strong verifiers to self-correct reasoning. In *Findings of the Association for Computational Linguistics: ACL 2024*
(pp. 15637–15653). https://doi.org/10.18653/v1/2024.findings-acl.924

Zhou, X., Li, G., Sun, Z., Liu, Z., Chen, W., Wu, J., Liu, J., Feng, R., & Zeng, G. (2024). D-Bot: Database diagnosis
system using large language models. *Proceedings of the VLDB Endowment, 17*(10).
https://doi.org/10.14778/3675034.3675043
