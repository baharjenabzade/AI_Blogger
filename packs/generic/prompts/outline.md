Plan a blog post for $company_name ($location).
Topic: $topic
Angle: $angle
Primary keyword: $primary_keyword
Secondary keywords: $secondary_keywords
Tone: $tone
$part_two_note

Plan:
- hook: 1-3 sentences that make the reader care (a fact, deadline or consequence from the sources)
- summary: 2-3 sentences on what changed and who is affected
- sections: 5-7 H2 sections in a logical order, each with key points and 0-3 H3 subheadings.
  At least one H2 must contain the exact primary keyword. Do not include an FAQ section.
- table: one useful table built ONLY from facts in the sources (e.g. requirements, dates,
  fees, before/after). Put it after the section given in after_section (1-based).
- chart: one chart built ONLY from facts in the sources: "timeline" (dates + what happened)
  or "bar" (numbers you can cite). Put it after the section given in after_section.
- image_queries: 2-4 short stock-photo searches (e.g. "Vancouver skyline", "passport
  application form"). Prefer local scenes ($local_terms). No logos or people's faces.

Rules: $writing_rules

Return JSON matching this schema: $schema

Sources:
$sources
