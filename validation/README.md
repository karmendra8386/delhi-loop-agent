# Attribution validation

`validate_attribution.py` replays the two station-backed live
episodes committed under `../traces/` (Delhi, Nov 27 and Nov 28,
2026) through the attribution rules, rebuilt from the raw feed
payloads the runs actually consumed, and checks the outputs against
the recorded attributions and the recorded station evidence:

- every signal check's status reproduces exactly, both days;
- the ranked top-3 reproduces exactly (traffic #1 both days);
- stubble burning is **not supported** on 0 FIRMS detections;
- waste burning **discriminates** between the two days: not supported
  on Nov 27 (uniform citywide night rise — trapping) and supported on
  Nov 28, with the replayed finding naming the three hotspot stations
  (Wazirpur, Punjabi Bagh, Sector-125 Noida);
- the v2 feed-sanitisation pass changes no signal status on this real
  data.

Run it: `.venv/bin/python validation/validate_attribution.py`
(writes `results.json`; exit code 1 on any failure). The same checks
run inside the test suite as `tests/test_attribution_validation.py`.

What this does **not** validate: the rules' correctness against
independent ground truth (e.g. a published source-apportionment study
for the same hours). It validates that the rules, applied to the
recorded station evidence, produce the recorded conclusions — and
that the headline discrimination (waste burning flipping between two
adjacent days on station evidence) is a property of the data and the
rules, not of a hand-written narrative. The 2024 published-record
comparison remains blocked on OpenAQ station history — see
`../known_failures.md` §1.
