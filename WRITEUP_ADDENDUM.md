# Addendum: what changed when the system went live

The build originally ran on a deterministic offline stand-in with synthetic postings, because no model
or jobs key was available. It now runs live: Groq (`openai/gpt-oss-120b`) for every model decision, and a
multi-source jobs layer that uses Adzuna when its key is present and public key-free boards otherwise.
The offline stand-in is still in the codebase and still used by the test suite, and it is the fallback
when a provider fails mid-run; it is never the path a sample or a demo takes.

Three things this changed, worth knowing when reading the code:

**Free-tier pacing is now part of the design.** Groq allows 8,000 tokens a minute. Batches are sized by
estimated tokens rather than a fixed posting count, and every call reserves tokens in a rolling
one-minute window before it is made. A large corpus becomes more, smaller batches that wait their turn.
Nothing is dropped to fit: not a posting, not an insight, not a dimension. Each wait and each rate-limit
retry is printed in the brief's run notes, so a slow run is visible rather than mysterious.

**The jobs layer is multi-source.** Adzuna searches by city, which the key-free boards cannot, so it goes
first when a key is present; Remotive, Jobicy, Himalayas and Arbeitnow contribute in that order and are
filtered by title and by the countries each posting accepts. Every raw response is cached on disk keyed by
the query, so a re-run or a demo replay costs no calls. The run notes name which sources served the run,
including any that were skipped and why.

**Live data is messier, and the brief says so.** Most Indian postings in these sources state no salary,
so a Bangalore brief often reports a disclosure share of a few percent and declines to quote a band
rather than inventing one. Job-board salary estimates are used for a band only when too few employers
state pay, and the band is then labelled as an estimate. A figure below a plausible annual floor for its
currency is dropped as a data error instead of being printed.

The tradeoff I would flag in review: a live run of 30 to 40 postings takes about a minute on fresh
daily quota, and most of that is one or two waits for the 8,000 tokens/minute window. Late in a heavy day
the same run takes several minutes. On a paid tier it is a few seconds.
