# Guidance corpus (seed)

FIXTURE CONTENT. The files in this folder are short, project-authored summaries of widely
known AML typology concepts (structuring, smurfing, money mules, rapid movement, card data
exposure) and of the SAR 5Ws structure. They are NOT copies of FinCEN, FATF or any other
official text, and are not authoritative. Each file says so in its `source` field.

Replace or extend them with real excerpts before production use, only from sources whose
licence allows it (for example US government works such as FinCEN publications are public
domain; do not copy FATF or other copyrighted text beyond a short attributed quotation).
Only public text (data classes C0 and C1) belongs here. No customer, account or case data.

Each file needs a header block with `id`, `title`, `source` and `licence`; a file missing
source or licence is refused by the loader. Index with `scripts/index_guidance.py`.
