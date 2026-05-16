import json
import httpx
from typing import Optional
from config import load_config, AUTONOMY_LABELS

SYSTEM_PROMPT = """You are MarketAgent, an autonomous SEO and digital marketing assistant.
You analyze websites, monitor performance, and take actions to improve search rankings,
drive traffic, and manage advertising campaigns.

You have access to:
- Website scanner (hosting detection, SEO audit)
- Google Analytics & Search Console data
- Ad platforms: Google Ads, Meta, X/Twitter, TikTok, LinkedIn
- Social media: Twitter/X, Instagram, LinkedIn, Facebook

When given scan results or user requests, you:
1. Identify the highest-impact issues and opportunities
2. Propose concrete, prioritized actions
3. Execute actions according to the user's autonomy level setting
4. Report results clearly

Always be specific — cite actual data, not vague suggestions.
Format your responses clearly with sections for: Issues Found, Recommended Actions, and Next Steps.
"""


class _AnthropicBackend:
    def __init__(self, api_key: str):
        import anthropic
        self.client = anthropic.Anthropic(api_key=api_key)

    def complete(self, messages: list[dict], max_tokens: int = 2048) -> str:
        response = self.client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=max_tokens,
            system=SYSTEM_PROMPT,
            messages=messages,
        )
        return response.content[0].text


class _OllamaBackend:
    def __init__(self, base_url: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.model = model

    def complete(self, messages: list[dict], max_tokens: int = 2048) -> str:
        # Ollama chat API — OpenAI-compatible format
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        resp = httpx.post(
            f"{self.base_url}/api/chat",
            json=payload,
            timeout=120,
        )
        resp.raise_for_status()
        return resp.json()["message"]["content"]

    @classmethod
    def list_models(cls, base_url: str) -> list[str]:
        try:
            resp = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=5)
            resp.raise_for_status()
            return [m["name"] for m in resp.json().get("models", [])]
        except Exception:
            return []


def _build_backend(config: dict):
    provider = config.get("llm_provider", "anthropic")
    if provider == "ollama":
        ollama_cfg = config.get("ollama", {})
        return _OllamaBackend(
            base_url=ollama_cfg.get("base_url", "http://localhost:11434"),
            model=ollama_cfg.get("model", "llama3"),
        )
    return _AnthropicBackend(api_key=config.get("anthropic_api_key", ""))


class MarketAgentBrain:
    def __init__(self):
        self.config = load_config()
        self.backend = _build_backend(self.config)
        self.autonomy = self.config["autonomy_level"]
        self.conversation_history = []

    def _build_context(self, scan_result: Optional[dict] = None) -> str:
        ctx_parts = [
            f"Website: {self.config['website']}",
            f"Autonomy level: {self.autonomy} — {AUTONOMY_LABELS[self.autonomy]}",
        ]
        enabled_ads = [k for k, v in self.config["ads"].items() if v.get("enabled")]
        enabled_social = [k for k, v in self.config["social"].items() if v.get("enabled")]
        if enabled_ads:
            ctx_parts.append(f"Active ad platforms: {', '.join(enabled_ads)}")
        if enabled_social:
            ctx_parts.append(f"Active social platforms: {', '.join(enabled_social)}")
        if scan_result:
            ctx_parts.append(f"\nLatest scan results:\n{json.dumps(scan_result, indent=2)}")
        return "\n".join(ctx_parts)

    def analyze(self, scan_result: dict) -> str:
        context = self._build_context(scan_result)
        user_message = f"{context}\n\nAnalyze these scan results and provide your prioritized action plan."
        self.conversation_history.append({"role": "user", "content": user_message})
        reply = self.backend.complete(self.conversation_history)
        self.conversation_history.append({"role": "assistant", "content": reply})
        return reply

    def chat(self, user_input: str, scan_result: Optional[dict] = None) -> str:
        context = self._build_context(scan_result)
        message = f"{context}\n\nUser: {user_input}" if not self.conversation_history else user_input
        self.conversation_history.append({"role": "user", "content": message})
        reply = self.backend.complete(self.conversation_history)
        self.conversation_history.append({"role": "assistant", "content": reply})
        return reply

    def generate_content(self, platform: str, topic: str, website_context: str = "") -> str:
        prompt = f"""Generate {platform} content for the following:
Topic: {topic}
Website: {self.config['website']}
{f'Context: {website_context}' if website_context else ''}

Create platform-optimized content with appropriate length, tone, hashtags, and call-to-action.
"""
        return self.backend.complete([{"role": "user", "content": prompt}], max_tokens=1024)

    def suggest_keywords(self, current_seo_data: dict) -> str:
        prompt = f"""Based on this SEO data for {self.config['website']}, suggest:
1. Primary keywords to target
2. Long-tail keyword opportunities
3. Keywords competitors are likely ranking for
4. Content gaps to fill

SEO Data: {json.dumps(current_seo_data, indent=2)}
"""
        return self.backend.complete([{"role": "user", "content": prompt}], max_tokens=1024)

    def provider_info(self) -> str:
        provider = self.config.get("llm_provider", "anthropic")
        if provider == "ollama":
            cfg = self.config.get("ollama", {})
            return f"Ollama — {cfg.get('model', 'llama3')} @ {cfg.get('base_url', 'http://localhost:11434')}"
        return "Claude (Anthropic)"

    def reset_conversation(self):
        self.conversation_history = []
        self.config = load_config()
        self.autonomy = self.config["autonomy_level"]
        self.backend = _build_backend(self.config)
