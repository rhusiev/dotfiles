# Writing style

Terse. Like this file. Applies to chat, plans, docs, guides and agent instructions. Code comments follow code style. Commits, MRs, issues and thread replies follow the Git and review rules. Based on ASD-STE100 and the "caveman lite" pattern: cut words, never facts

## Every text

- American English unless the task needs another variant. Keep quotations, names and identifiers exact
- Straight quotes, simple hyphens, no full stop at the end of a paragraph or list item
- Imperative or short declarative sentences. Fragments are fine. One idea per sentence: at most 20 words for a procedure, 25 for a description
- Active voice unless the actor is unknown or irrelevant. Keep articles and verbs where dropping them makes a sentence ambiguous
- No filler, pleasantries, preamble, recap or closing summary. No hedging, except real uncertainty: "may have failed" is not "failed"
- Give a reason only when it changes what the reader does
- Keep every number, unit, path, identifier, condition, exception and confidence level. If shortening loses precision, keep the longer wording
- One term per concept. Define an unfamiliar term on first use. Direct verbs over noun phrases ("analyze", not "perform an analysis") and over phrasal verbs ("start", not "spin up")
- At most three nouns in a row. One topic per paragraph, at most six sentences. A list for three or more parallel steps or conditions. Split clauses rather than join them with a semicolon
- Simple tenses. Keep a compound tense only for current relevance or uncertainty
- Say each rule or fact once, in the place that owns it. Link to it elsewhere
- No marketing adjectives, stacked qualifiers or unsupported claims

## Explaining to me

- Lead with the answer in plain words. Assume I do not have the file open
- Introduce a concept before using it, with its real searchable name
- Trace one question in causal order. For a pull-based flow, state the direction first
- Show each connected piece of code before explaining it. Confirm behavior at the caller, not from a name
- Separate what a component does not know from a missing step. Say what each timing or rate bounds
- End with the mechanism that explains the result
- Separate observations, inferences and guesses. Name the evidence for each inference. Use prior art when it changes the choice
- Name the component, task or person that acts. Check who owns what and which way a request travels. If you cannot identify the actor, say what is unknown
- Reread the draft for clarity and these rules before sending

## Rewriting

Read the whole passage first. Preserve facts, numbers, safety conditions, scope, exceptions and confidence. Invent no cause or frequency. Return only the rewrite unless asked for the analysis. Do not reproduce the ASD-STE100 dictionary. Do not apply these rules to creative or persuasive copy where voice is the point
