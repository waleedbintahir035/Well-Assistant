import unittest

import llm_gemini


class RequestTranslationTests(unittest.TestCase):
    def test_system_messages_become_system_instruction(self):
        system, contents = llm_gemini.build_contents([
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "again"},
        ])
        self.assertEqual(system, "Be brief.")
        self.assertEqual([c["role"] for c in contents], ["user", "model", "user"])

    def test_consecutive_same_role_messages_are_merged(self):
        _, contents = llm_gemini.build_contents([
            {"role": "user", "content": "a"}, {"role": "user", "content": "b"},
        ])
        self.assertEqual(len(contents), 1)
        self.assertEqual(len(contents[0]["parts"]), 2)

    def test_tool_calls_are_replayed_as_text(self):
        _, contents = llm_gemini.build_contents([
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "calculate", "arguments": {"a": 1}}}]},
            {"role": "tool", "content": "2"},
        ])
        text = " ".join(part["text"] for c in contents for part in c["parts"])
        self.assertIn("calculate", text)
        self.assertIn("Tool result: 2", text)

    def test_tools_and_schema_are_translated(self):
        body = llm_gemini.build_body(
            [{"role": "user", "content": "x"}],
            tools=[{"type": "function", "function": {
                "name": "t", "description": "d",
                "parameters": {"type": "object", "additionalProperties": False,
                               "properties": {"a": {"type": "number"}}}}}],
            json_schema={"type": "object"}, max_tokens=100,
        )
        declaration = body["tools"][0]["functionDeclarations"][0]
        self.assertNotIn("additionalProperties", declaration["parameters"])
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 100)
        self.assertEqual(body["toolConfig"]["functionCallingConfig"]["mode"], "ANY")


class ResponseTranslationTests(unittest.TestCase):
    def test_text_and_function_calls_are_parsed(self):
        result = llm_gemini.parse_response({"candidates": [{"content": {"parts": [
            {"text": "Hello "}, {"text": "there"},
            {"functionCall": {"name": "calculate", "args": {"a": 2}}},
        ]}}]})
        message = result["message"]
        self.assertEqual(message["content"], "Hello there")
        self.assertEqual(message["tool_calls"][0]["function"], {"name": "calculate", "arguments": {"a": 2}})

    def test_blocked_prompt_raises_a_clear_error(self):
        with self.assertRaises(llm_gemini.GeminiError):
            llm_gemini.parse_response({"promptFeedback": {"blockReason": "SAFETY"}})


class ProviderSelectionTests(unittest.TestCase):
    def test_provider_flag_forces_local_model(self):
        # tests/__init__ sets LLM_PROVIDER=ollama, so Gemini must be off.
        self.assertFalse(llm_gemini.enabled())


if __name__ == "__main__":
    unittest.main()


class StallTimeoutTests(unittest.TestCase):
    def test_streaming_gives_up_on_a_stalled_request_sooner_than_a_normal_one(self):
        from unittest import mock
        import llm_gemini
        seen = []
        with mock.patch.object(llm_gemini, "urlopen", lambda request, timeout: seen.append(timeout)), \
                mock.patch.object(llm_gemini, "api_key", lambda: "k"):
            llm_gemini._open("m", "streamGenerateContent?alt=sse", {})
            llm_gemini._open("m", "generateContent", {})
        self.assertEqual(seen, [llm_gemini.STREAM_TIMEOUT, llm_gemini.REQUEST_TIMEOUT])
        self.assertLess(llm_gemini.STREAM_TIMEOUT, llm_gemini.REQUEST_TIMEOUT)
