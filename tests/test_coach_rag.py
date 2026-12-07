import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

# Allow running cleanly even in lightweight Python environments without optional deps.
if "dotenv" not in sys.modules:
    try:
        import dotenv  # noqa: F401
    except ModuleNotFoundError:
        dotenv_mod = types.ModuleType("dotenv")
        dotenv_mod.load_dotenv = lambda *a, **kw: False
        sys.modules["dotenv"] = dotenv_mod

if "aiohttp" not in sys.modules:
    try:
        import aiohttp  # noqa: F401
    except ModuleNotFoundError:
        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_mod.ClientTimeout = lambda **kw: None
        aiohttp_mod.ClientError = Exception
        aiohttp_mod.ClientSession = object
        sys.modules["aiohttp"] = aiohttp_mod

from services.coach_ai import (  # noqa: E402
    _build_system_instruction,
    generate_coach_reply,
    is_hardship_intent,
    is_home_workout_intent,
    is_meal_plan_intent,
    is_paid_issue_intent,
    is_payment_details_intent,
)
from services.coach_rag import CoachHybridRetriever, CoachRAGPipeline, EMB_PATH, KB_PATH  # noqa: E402


class CoachRAGTests(unittest.TestCase):
    def test_kb_and_embeddings_are_in_sync(self):
        kb_docs = json.loads(KB_PATH.read_text(encoding="utf-8"))
        emb_data = json.loads(EMB_PATH.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(kb_docs), 16)
        self.assertEqual([d["id"] for d in kb_docs], emb_data["ids"])
        self.assertEqual(len(emb_data["embeddings"]), len(kb_docs))
        self.assertEqual(emb_data["dims"], 3072)

    def test_scope_resolution_isolates_meal_plan_and_paid_members(self):
        meal_scopes = CoachRAGPipeline.resolve_scopes(
            is_meal_plan_request=True,
            is_home_workout_request=False,
            is_paid_member=False,
            is_paid_issue=False,
        )
        self.assertEqual(meal_scopes, {"meal_plan", "shared"})
        self.assertNotIn("workout_sales", meal_scopes)

        paid_scopes = CoachRAGPipeline.resolve_scopes(
            is_meal_plan_request=False,
            is_home_workout_request=False,
            is_paid_member=True,
            is_paid_issue=False,
        )
        self.assertNotIn("workout_sales", paid_scopes)
        self.assertIn("paid_member", paid_scopes)
        self.assertIn("workout", paid_scopes)

        home_scopes = CoachRAGPipeline.resolve_scopes(
            is_meal_plan_request=False,
            is_home_workout_request=True,
            is_paid_member=False,
            is_paid_issue=False,
        )
        self.assertEqual(home_scopes, {"workout", "shared", "meal_plan"})

    def test_intent_classification_separates_flows(self):
        self.assertTrue(is_meal_plan_intent("የምግብ ፕላን ቅናሽ አለ?"))
        self.assertTrue(is_meal_plan_intent("የምግብ ፕላኔ ጸድቋል እንዴት ልክፈል?"))
        self.assertTrue(is_meal_plan_intent("የምግብ እቅዱን ላክልኝ"))
        self.assertTrue(is_meal_plan_intent("I only want the meal plan"))
        self.assertFalse(is_meal_plan_intent("ፕሮግራሙ ምን ያካትታል?"))

        self.assertTrue(is_home_workout_intent("እቤት ክፍሌ ውስጥ ሆኜ መስራት የምችለው ነገር ነው?"))
        self.assertTrue(is_home_workout_intent("Can I do this without gym equipment?"))

        self.assertTrue(is_hardship_intent("ተማሪ ነኝ ብር የለኝም"))
        self.assertTrue(is_paid_issue_intent("ከፍያለሁ ግን እቅዴ አልተከፈተም"))
        self.assertTrue(is_payment_details_intent("የቴሌብር ወይም የባንክ አካውንት ቁጥር ስጠኝ"))

    def test_system_instruction_uses_retrieved_rag_context(self):
        sentinel = "[WPS Fix]\nOpen PDF using WPS Office to activate video links."
        inst = _build_system_instruction(
            gender="FEMALE",
            clean_name="Sarah",
            price=1299.0,
            vocative="እህቴ Sarah",
            pronoun="አንቺ",
            verb_ending="እንድትሰሪ / ብትጀምሪ",
            is_home_workout_request=True,
            rag_context=sentinel,
        )
        self.assertIn(sentinel, inst)
        self.assertIn("100% በጂም መሳሪያዎች", inst)


class CoachRAGAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_retriever_lexical_and_vector_hybrid_ranking(self):
        retriever = CoachHybridRetriever()
        # Disable live embedding call by passing an explicit zero vector of matching dim
        zero_vec = [0.0] * retriever._dim
        docs = await retriever.aget_relevant_documents(
            "ቪዲዮ አይከፍትም PDF link click here",
            allowed_scopes={"workout", "shared", "paid_member"},
            k=3,
            query_vec=zero_vec,
        )
        self.assertTrue(any(d.id == "support_video_link_wps_fix" for d in docs))

        meal_docs = await retriever.aget_relevant_documents(
            "የምግብ ፕላን ዋጋ እና 1299",
            allowed_scopes={"meal_plan", "shared"},
            k=4,
            query_vec=zero_vec,
        )
        self.assertTrue(all(d.scope in {"meal_plan", "shared"} for d in meal_docs))
        self.assertTrue(any(d.id == "meal_plan_separate_product" for d in meal_docs))

    async def test_generate_coach_reply_injects_rag_into_gemini_prompt(self):
        captured = {}

        async def _fake_call_gemini(*, prompt: str, system_instruction: str):
            captured["prompt"] = prompt
            captured["system_instruction"] = system_instruction
            return "ሰላም እህቴ Sarah! እቤት ያለ እቃ አይሰራም፤ ግን በግል የምግብ ፕላን ውጤት ማምጣት ትችያለሽ!\n[Fake Button]"

        retriever = CoachHybridRetriever()
        # Ensure offline lexical-only path when API mock runs
        with patch.object(retriever, "_embed_query", new=AsyncMock(return_value=None)):
            pipeline = CoachRAGPipeline(retriever=retriever)
            with (
                patch("services.coach_ai.get_coach_rag_pipeline", return_value=pipeline),
                patch("services.coach_ai.call_gemini_api", side_effect=_fake_call_gemini),
            ):
                reply = await generate_coach_reply(
                    query="እቤት ክፍሌ ውስጥ ሆኜ መስራት የምችለው ነገር ነው?",
                    user={"full_name": "Sarah", "gender": "FEMALE", "goal": "FATLOSS"},
                    price=1299.0,
                )

        self.assertIn("8-Week Workout Program Is 100% Gym-Only", captured["system_instruction"])
        self.assertIn("Honest Answer for Home-Only Clients", captured["system_instruction"])
        self.assertNotIn("[Fake Button]", reply)


if __name__ == "__main__":
    unittest.main()
