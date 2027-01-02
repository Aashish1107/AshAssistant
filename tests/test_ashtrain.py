import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashtrain.data import build_sft, decision_examples  # noqa: E402

try:
    import torch  # noqa: F401
    import transformers  # noqa: F401
    import peft  # noqa: F401
    HAVE_TORCH = True
except ImportError:
    HAVE_TORCH = False


def trajectory(passed=None, rating=None, broken=False, turns=2):
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "fix the bug"}]
    for i in range(turns - 1):
        args = "{bad json" if broken and i == 0 else json.dumps({"path": "a.py"})
        msgs.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": args}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "name": "read_file", "content": "x = 1"})
    msgs.append({"role": "assistant", "content": "Fixed it."})
    tools = [{"type": "function", "function": {"name": "read_file", "description": "read",
                                               "parameters": {"type": "object", "properties": {}}}}]
    return {"messages": msgs, "tools": tools, "rating": rating,
            "outcome": None if passed is None else {"passed": passed}}


class DataTests(unittest.TestCase):
    def test_rlm_style_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "t.jsonl"
            rows = [trajectory(passed=True), trajectory(passed=False), trajectory(rating="good", turns=3),
                    trajectory(), trajectory(passed=True, turns=1), trajectory(passed=True, broken=True, turns=3)]
            src.write_text("\n".join(json.dumps(r) for r in rows))
            out = Path(tmp) / "sft.jsonl"
            stats = build_sft([src], out)
            self.assertEqual(stats.trajectories, 6)
            self.assertEqual(stats.dropped_failed, 2)        # the failed one and the unjudged one
            self.assertEqual(stats.dropped_single_turn, 1)
            self.assertEqual(stats.kept, 3)
            self.assertEqual(stats.dropped_broken, 1)        # the turn with broken JSON arguments
            samples = [json.loads(l) for l in out.read_text().splitlines()]
            self.assertEqual(len(samples), stats.samples)
            self.assertTrue(all(s["messages"][-1]["role"] == "assistant" for s in samples))
            pairs = decision_examples([src])
            self.assertIn("read_file", {label for _, label in pairs})
            self.assertIn("answer", {label for _, label in pairs})


@unittest.skipUnless(HAVE_TORCH, "PyTorch, transformers and peft are not installed")
class TorchTests(unittest.TestCase):
    @staticmethod
    def tiny():
        import torch
        from transformers import Qwen3Config, Qwen3ForCausalLM
        torch.manual_seed(0)
        cfg = Qwen3Config(vocab_size=300, hidden_size=48, intermediate_size=96, num_hidden_layers=2,
                          num_attention_heads=4, num_key_value_heads=2, head_dim=12, max_position_embeddings=512)
        return Qwen3ForCausalLM(cfg)

    @staticmethod
    def tokenizer():
        from tokenizers import Tokenizer, models, pre_tokenizers
        from transformers import PreTrainedTokenizerFast
        vocab = {chr(i): i for i in range(256)}
        for i, t in enumerate(["<|im_start|>", "<|im_end|>", "<pad>"]):
            vocab[t] = 256 + i
        tk = Tokenizer(models.WordLevel(vocab=vocab, unk_token=" "))
        tk.pre_tokenizer = pre_tokenizers.Split("", "isolated")
        tok = PreTrainedTokenizerFast(tokenizer_object=tk, pad_token="<pad>", eos_token="<|im_end|>")
        tok.add_special_tokens({"additional_special_tokens": ["<|im_start|>", "<|im_end|>"]})
        tok.chat_template = ("{% for m in messages %}<|im_start|>{{ m.role }}\n{{ m.content }}"
                             "{% if m.tool_calls %}{% for c in m.tool_calls %}[{{ c.function.name }}]{% endfor %}{% endif %}"
                             "<|im_end|>\n{% endfor %}{% if add_generation_prompt %}<|im_start|>assistant\n{% endif %}")
        return tok

    def test_mhc_retrofit_is_exact_at_init_and_learns(self):
        import torch
        from ashtrain.mhc import mhc_parameters, mixing_report, retrofit_mhc, sinkhorn
        model = self.tiny().eval()
        ids = torch.randint(0, 300, (2, 11))
        with torch.no_grad():
            base = model(ids).logits
        retrofit_mhc(model, 4)
        with torch.no_grad():
            self.assertLess(float((base - model(ids).logits).abs().max()), 1e-3)
        m = sinkhorn(torch.randn(3, 4, 4))
        self.assertLess(float((m.sum(-2) - 1).abs().max()), 1e-5)
        model.train()
        opt = torch.optim.AdamW(mhc_parameters(model), lr=1e-2)
        first = None
        for _ in range(15):
            loss = model(ids, labels=ids).loss
            first = first if first is not None else float(loss)
            loss.backward(); opt.step(); opt.zero_grad()
        self.assertLess(float(loss), first)
        self.assertGreater(mixing_report(model)["res_moved"], 1e-4)    # H_res is trainable, not saturated

    def test_sft_and_mhc_compare_run(self):
        from ashtrain.sft import SFTConfig, compare_mhc, train
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "sft.jsonl"
            build_sft_rows = [{"messages": [{"role": "user", "content": f"say {i}"},
                                            {"role": "assistant", "content": f"ok {i}"}], "tools": []}
                              for i in range(12)]
            data.write_text("\n".join(json.dumps(r) for r in build_sft_rows))
            tok = self.tokenizer()
            cfg = SFTConfig(model="tiny", data=str(data), out=str(Path(tmp) / "run"), steps=4, batch=2,
                            micro_batch=1, max_len=256, eval_every=2, gradient_checkpointing=False,
                            target_modules=["q_proj", "v_proj"])
            report = train(cfg, model=self.tiny(), tokenizer=tok, log=None)
            self.assertTrue((Path(tmp) / "run" / "adapter").exists())
            self.assertEqual(len(report["history"]), 2)
            result = compare_mhc(cfg, log=lambda *_: None, model_factory=self.tiny, tokenizer=tok)
            self.assertIn("mhc_wins", result)
            self.assertTrue((Path(tmp) / "run" / "mhc" / "mhc.pt").exists())

    def test_latent_link(self):
        import torch
        from ashtrain.latent import RecursiveLink, latent_steps, train_link
        model = self.tiny()
        ctx = torch.randint(0, 300, (1, 9))
        ans = torch.randint(0, 300, (1, 5))
        link = RecursiveLink(48)
        past, latents, logits = latent_steps(model, link, ctx, m=4)
        self.assertEqual(len(latents), 4)
        self.assertEqual(tuple(logits.shape), (1, 1, 300))
        h = torch.randn(1, 1, 48)
        self.assertTrue(torch.allclose(link(h), h))        # W2 starts at zero: the identity
        trained = train_link(model, [(ctx, ans)], m=3, stage="outer", steps=25, lr=5e-3, log=None)
        from ashtrain.latent import outer_loss
        start = outer_loss(model, RecursiveLink(48), ctx, ans, 3).item()
        end = outer_loss(model, trained, ctx, ans, 3).item()
        self.assertLess(end, start)
        self.assertFalse(any(p.requires_grad for p in model.parameters()))   # the model stayed frozen

    def test_export_merge_and_mhc_refusal(self):
        import torch
        from peft import LoraConfig, get_peft_model
        from ashtrain.export import merge
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            base = self.tiny()
            base.save_pretrained(tmp / "base")
            self.tokenizer().save_pretrained(tmp / "base")
            lora = get_peft_model(self.tiny(), LoraConfig(r=4, target_modules=["q_proj"], init_lora_weights=False))
            (tmp / "run").mkdir()
            lora.save_pretrained(str(tmp / "run" / "adapter"))
            merged_dir = merge(str(tmp / "base"), str(tmp / "run" / "adapter"), tmp / "merged", dtype="float32", log=None)
            from transformers import AutoModelForCausalLM
            merged = AutoModelForCausalLM.from_pretrained(merged_dir)
            ids = torch.randint(0, 300, (1, 8))
            with torch.no_grad():
                self.assertTrue(torch.allclose(merged(ids).logits, lora(ids).logits, atol=1e-4))
            torch.save({"n": 4, "state": {}}, tmp / "run" / "mhc.pt")
            with self.assertRaises(ValueError):
                merge(str(tmp / "base"), str(tmp / "run" / "adapter"), tmp / "merged2", log=None)

    def test_decision_head(self):
        import random
        from ashtrain.head import DecisionHead, train_head
        rng = random.Random(0)
        labels = ["read_file", "bash", "answer"]
        centers = {l: [rng.gauss(0, 1) for _ in range(16)] for l in labels}
        emb = {l: [rng.gauss(0, 1) for _ in range(8)] for l in labels}
        feats, ys = [], []
        for _ in range(150):
            l = rng.choice(labels)
            feats.append([c + rng.gauss(0, 0.3) for c in centers[l]])
            ys.append(l)
        head = DecisionHead(train_head(feats[:120], ys[:120], emb, epochs=150, log=None))
        acc = sum(head.predict(f)[0] == y for f, y in zip(feats[120:], ys[120:])) / 30
        self.assertGreater(acc, 0.9)
        with tempfile.TemporaryDirectory() as tmp:
            head.save_json(Path(tmp) / "h.json")
            again = DecisionHead.load_json(Path(tmp) / "h.json")
            self.assertEqual(again.predict(feats[0])[0], head.predict(feats[0])[0])
            self.assertEqual(again.predict(feats[0], allowed=["bash"])[0], "bash")


if __name__ == "__main__":
    unittest.main()
