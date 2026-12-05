"""Game builds whose navigation inputs are identical (Claude 2026-10-20). 2.7.2.0 (Steam 2026-10-20 20:10 +08) is a bug-fix
patch: params/maps/MSB/HKX/navmesh unchanged (user audit 20:28), so data built on 2.7.1.0 stays valid."""
V2710='1a3547101327f65d0c76da2f9190ac0aa66871ea42bae2aecc61e11a8b597891'
V2720='f9118fea2cfd8fa3901e8060bfadb1552cb2471771ded8a5b662c4e298ffb328'
EQUIVALENT=({V2710,V2720},)
def same_data_build(live,data):
    a,b=(live or '').lower(),(data or '').lower()
    return a==b or any(a in g and b in g for g in EQUIVALENT)
