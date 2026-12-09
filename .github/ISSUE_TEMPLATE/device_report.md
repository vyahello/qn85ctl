---
name: Device compatibility report
about: Share what works on your Samsung TV model so others know what to expect
labels: compatibility
---

**Model:** (e.g. QE55QN85BAUXUA)
**Firmware:** (Settings > Support > About This TV, e.g. T-PTMDEUC-1722.1)
**Tizen version:** (from `qn85ctl device info`)

**`qn85ctl device capabilities --json`** (raw section)

```json
```

**`qn85ctl device probe`** (table)

```
```

**Did these work?**
- [ ] `qn85ctl inventory`
- [ ] `qn85ctl apps launch --name <app>`
- [ ] Companion app installed and sending RAM samples
- [ ] Companion app reports CPU load (not "n/a")

> ⚠️ Don't include the DUID (`device duid --reveal`), MAC address or monitor token.
