"""Observed storage faults, ancestry corruption and JSONL boundary contracts."""
from dataclasses import replace
import errno
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from ecosound import evolution
from tests.test_evolution import synthetic_evaluator

class CheckpointStorageFailureTests(unittest.TestCase):
    def test_failed_checkpoint_keeps_previous_state_and_resume_replays_tail(self):
        config=evolution.CampaignConfig(name='disk-recovery',seed=741,evaluations=69,
                                       initial_population=8,checkpoint_every=16,batch_size=8)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);interrupted=root/'interrupted';whole=root/'whole'
            expected=evolution.run_campaign(config,whole,evaluator=synthetic_evaluator)
            real_atomic=evolution._atomic_json
            def run_out_of_space(path,value):
                if path.name=='checkpoint.json' and value['evaluated']==32:
                    path.with_name(path.name+'.tmp').write_text('{partial checkpoint')
                    raise OSError(errno.ENOSPC,'No space left on device')
                return real_atomic(path,value)
            with patch.object(evolution,'_atomic_json',side_effect=run_out_of_space):
                with self.assertRaises(OSError):evolution.run_campaign(config,interrupted,evaluator=synthetic_evaluator)
            self.assertEqual(json.loads((interrupted/'checkpoint.json').read_text())['evaluated'],16)
            self.assertEqual(len((interrupted/'lineage.jsonl').read_text().splitlines()),32)
            recovered=evolution.run_campaign(config,interrupted,resume=True,evaluator=synthetic_evaluator)
            self.assertEqual(evolution.state_signature(expected),evolution.state_signature(recovered))
            self.assertEqual((whole/'lineage.jsonl').read_bytes(),(interrupted/'lineage.jsonl').read_bytes())
            self.assertFalse((interrupted/'checkpoint.json.tmp').exists())

class CommittedHistoryIntegrityTests(unittest.TestCase):
    def config(self,**changes):
        return replace(evolution.CampaignConfig(name='history-integrity',seed=533,evaluations=13,
                       initial_population=4,random_injection=0.,batch_size=4,checkpoint_every=8),**changes)

    def test_committed_ancestor_genome_hash_mismatch_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);evolution.run_campaign(self.config(),root,evaluator=synthetic_evaluator)
            path=root/'lineage.jsonl';lines=path.read_text().splitlines();row=json.loads(lines[0])
            row['genome']['gain']=.1234567;lines[0]=json.dumps(row);path.write_text('\n'.join(lines)+'\n')
            with self.assertRaisesRegex(ValueError,'genome identity mismatch'):
                evolution.run_campaign(self.config(evaluations=20),root,resume=True,evaluator=synthetic_evaluator)

    def test_wrong_parent_order_generation_or_candidate_identity_is_refused(self):
        for defect in ('future_parent','generation','candidate_id','campaign_id'):
            with self.subTest(defect=defect),tempfile.TemporaryDirectory() as td:
                root=Path(td);evolution.run_campaign(self.config(),root,evaluator=synthetic_evaluator)
                path=root/'lineage.jsonl';lines=path.read_text().splitlines();row=json.loads(lines[4])
                if defect=='future_parent':row['parents']=[json.loads(lines[8])['id']]
                elif defect=='generation':row['generation']=99
                elif defect=='candidate_id':row['id']='wrong-id'
                else:row['campaign_id']='wrong-campaign'
                lines[4]=json.dumps(row);path.write_text('\n'.join(lines)+'\n')
                with self.assertRaises(ValueError):evolution.run_campaign(self.config(evaluations=20),root,resume=True,evaluator=synthetic_evaluator)

    def test_checksummed_checkpoint_archive_must_equal_replayed_history(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);state=evolution.run_campaign(self.config(),root,evaluator=synthetic_evaluator)
            state.archive.pop(next(iter(state.archive)));evolution.save_checkpoint(state,root)
            with self.assertRaisesRegex(ValueError,'differs from replayed'):
                evolution.run_campaign(self.config(evaluations=20),root,resume=True,evaluator=synthetic_evaluator)

    def test_pending_batch_cannot_reference_uncommitted_parent(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);state=evolution.run_campaign(self.config(),root,evaluator=synthetic_evaluator)
            self.assertEqual(len(state.pending),3)
            state.pending[0]['parents']=[state.pending[1]['id']];evolution.save_checkpoint(state,root)
            with self.assertRaisesRegex(ValueError,'missing or not earlier'):
                evolution.run_campaign(self.config(evaluations=20),root,resume=True,evaluator=synthetic_evaluator)

    def test_tampered_archive_transition_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);evolution.run_campaign(self.config(),root,evaluator=synthetic_evaluator)
            path=root/'lineage.jsonl';lines=path.read_text().splitlines();row=json.loads(lines[0])
            row['archive_transition']['previous_id']='invented-parent';lines[0]=json.dumps(row);path.write_text('\n'.join(lines)+'\n')
            with self.assertRaisesRegex(ValueError,'archive transition mismatch'):
                evolution.run_campaign(self.config(evaluations=20),root,resume=True,evaluator=synthetic_evaluator)

class PersistenceBoundaryCorpusTests(unittest.TestCase):
    def test_committed_prefix_truncation_corpus_refuses_without_changing_input(self):
        config=evolution.CampaignConfig(name='truncation-corpus',seed=417,evaluations=13,initial_population=4,batch_size=4,checkpoint_every=8)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);base=root/'baseline';evolution.run_campaign(config,base,evaluator=synthetic_evaluator)
            original=(base/'lineage.jsonl').read_bytes();offsets=[0];position=0
            for line in original.splitlines(keepends=True):position+=len(line);offsets.append(position)
            cuts=set(offsets[:-1]+[len(original)-1,len(original)-2,len(original)//2])
            for i,offset in enumerate(sorted(cuts)):
                with self.subTest(cut=offset):
                    folder=root/f'cut-{i}';shutil.copytree(base,folder);path=folder/'lineage.jsonl';bad=original[:offset];path.write_bytes(bad)
                    checkpoint=(folder/'checkpoint.json').read_bytes()
                    with self.assertRaises(ValueError):evolution.run_campaign(replace(config,evaluations=20),folder,resume=True,evaluator=synthetic_evaluator)
                    self.assertEqual(path.read_bytes(),bad);self.assertEqual((folder/'checkpoint.json').read_bytes(),checkpoint)

    def test_uncommitted_suffix_corpus_recovers_exactly(self):
        config=evolution.CampaignConfig(name='suffix-corpus',seed=417,evaluations=13,initial_population=4,batch_size=4,checkpoint_every=8)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);base=root/'baseline';evolution.run_campaign(config,base,evaluator=synthetic_evaluator)
            whole=evolution.run_campaign(replace(config,evaluations=29),root/'whole',evaluator=synthetic_evaluator)
            for i,suffix in enumerate((b'\n',b'{partial record',b'not json\n',b'{}\n',b'\xff\x00\n')):
                with self.subTest(suffix=suffix):
                    folder=root/f'suffix-{i}';shutil.copytree(base,folder);path=folder/'lineage.jsonl'
                    with path.open('ab') as f:f.write(suffix)
                    resumed=evolution.run_campaign(replace(config,evaluations=29),folder,resume=True,evaluator=synthetic_evaluator)
                    self.assertEqual(evolution.state_signature(whole),evolution.state_signature(resumed))
                    self.assertEqual(path.read_bytes(),(root/'whole'/'lineage.jsonl').read_bytes())

    def test_crlf_prefix_remains_valid_on_resume(self):
        config=evolution.CampaignConfig(name='crlf-corpus',seed=417,evaluations=13,initial_population=4,batch_size=4,checkpoint_every=8)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);base=root/'baseline';evolution.run_campaign(config,base,evaluator=synthetic_evaluator)
            whole=evolution.run_campaign(replace(config,evaluations=29),root/'whole',evaluator=synthetic_evaluator)
            path=base/'lineage.jsonl';path.write_bytes(path.read_bytes().replace(b'\n',b'\r\n'))
            resumed=evolution.run_campaign(replace(config,evaluations=29),base,resume=True,evaluator=synthetic_evaluator)
            self.assertEqual(evolution.state_signature(whole),evolution.state_signature(resumed))
            self.assertEqual(len([json.loads(line) for line in path.read_text().splitlines()]),29)

    def test_float_index_is_not_an_integer_history_identity(self):
        config=evolution.CampaignConfig(name='index-type',seed=417,evaluations=8,batch_size=4)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);evolution.run_campaign(config,root,evaluator=synthetic_evaluator)
            path=root/'lineage.jsonl';lines=path.read_text().splitlines();row=json.loads(lines[0]);row['index']=0.0;lines[0]=json.dumps(row);path.write_text('\n'.join(lines)+'\n')
            with self.assertRaisesRegex(ValueError,'identity/order mismatch'):
                evolution.run_campaign(replace(config,evaluations=9),root,resume=True,evaluator=synthetic_evaluator)

class ParentDistributionTests(unittest.TestCase):
    def test_cached_distribution_preserves_parent_draws_and_rng(self):
        import random
        for size in (1,2,3,97):
            for mode in ('parameter','topology','novelty'):
                with self.subTest(size=size,mode=mode):
                    rng=random.Random(517);state=evolution.CampaignState(evolution.CampaignConfig(mode=mode))
                    state.archive={str(i):{'id':str(i),'descriptors':{key:rng.random() for key in evolution.DESCRIPTOR_KEYS}} for i in range(size)}
                    direct_rng=random.Random(88);cached_rng=random.Random(88);distribution=evolution._parent_selection(state)
                    direct=[evolution._select_parent(state,direct_rng)['id'] for _ in range(50)]
                    cached=[evolution._select_parent(state,cached_rng,distribution)['id'] for _ in range(50)]
                    self.assertEqual(direct,cached);self.assertEqual(direct_rng.getstate(),cached_rng.getstate())

if __name__=='__main__':unittest.main()
