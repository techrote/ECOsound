"""Compare independently resumed platform-local campaigns; do not relabel drift as identity."""
from pathlib import Path
import argparse,json

def compare(canonical,other):
    a=json.loads(Path(canonical).read_text(encoding="utf-8"));b=json.loads(Path(other).read_text(encoding="utf-8"))
    for x in (a,b):
        assert x["schema"]=="ecosound.discovery-runtime.v1" and x["seed"]==20261204 and x["budget_per_mode"]==256
        assert x["selection_complete"] and len(x["selected"])==24 and x["map_elites_resumption"]=="PASS"
    assert a["source_manifest"]==b["source_manifest"]
    left=[x["genome_id"] for x in a["selected"]];right=[x["genome_id"] for x in b["selected"]]
    return {"schema":"ecosound.cross-platform-discovery.v1","canonical_host":a["host"],"other_host":b["host"],"source_manifest":a["source_manifest"],"canonical_ids":left,"other_ids":right,"ordered_roster_identity":"PASS" if left==right else "DIVERGENT","shared_genomes":len(set(left)&set(right)),"local_resume":{"canonical":a["map_elites_resumption"],"other":b["map_elites_resumption"]},"canonical_modes":a["matched_modes"],"other_modes":b["matched_modes"],"canonical_rejected":a["rejected"],"other_rejected":b["rejected"],"deployment":"Only the canonical Linux-selected bank is compiled for both operating systems. Local search drift is retained, not admitted as identity."}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("canonical");p.add_argument("other");p.add_argument("out",type=Path);x=p.parse_args();result=compare(x.canonical,x.other);x.out.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8");print(result["ordered_roster_identity"],result["shared_genomes"],"/24")
