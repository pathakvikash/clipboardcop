"""
AI integration with Ollama for clipboard analysis and summarization
"""

import logging
import requests
from typing import List, Optional, Dict
from datetime import datetime, timedelta

from .db import Database, ClipboardEntry

logger = logging.getLogger(__name__)


class OllamaAnalyzer:
    """Analyze and summarize clipboard content using Ollama"""
    
    def __init__(self, ollama_url: str = "http://localhost:11434", model: str = "ministral-3:3b"):
        """
        Initialize Ollama analyzer
        
        Args:
            ollama_url: URL to Ollama API endpoint
            model: Model name to use for analysis (e.g., 'llama2', 'mistral', 'neural-chat')
        """
        self.ollama_url = ollama_url
        self.model = model
        self._available_models = []
        self.timeout = 600
        self.connection_timeout = 5
    
    def is_available(self) -> bool:
        """Check if Ollama service is available, falling back to first available model if needed"""
        try:
            response = requests.get(
                f"{self.ollama_url}/api/tags",
                timeout=self.connection_timeout
            )
            
            if response.status_code == 200:
                data = response.json()
                models = data.get('models', [])
                self._available_models = [m.get('name') for m in models]
                
                if not self._available_models:
                    logger.warning("Ollama is running but no models are installed")
                    return False
                
                # If our model is available, great
                if self.model in self._available_models:
                    logger.info(f"Ollama is available with model {self.model}")
                    return True
                
                # Fallback to first available model
                logger.warning(
                    f"Model '{self.model}' not found. "
                    f"Falling back to '{self._available_models[0]}'. "
                    f"Available: {self._available_models}"
                )
                self.model = self._available_models[0]
                return True
            else:
                logger.warning(f"Ollama API returned status {response.status_code}")
                return False
                
        except requests.exceptions.Timeout:
            logger.warning(f"Ollama connection timeout at {self.ollama_url}")
            return False
        except requests.exceptions.ConnectionError as e:
            logger.warning(f"Cannot connect to Ollama at {self.ollama_url}: {e}")
            return False
        except Exception as e:
            logger.warning(f"Ollama service error: {type(e).__name__}: {e}")
            return False
    
    def get_available_models(self) -> List[str]:
        """Fetch available models from Ollama"""
        try:
            response = requests.get(
                f"{self.ollama_url}/api/tags",
                timeout=self.connection_timeout
            )
            if response.status_code == 200:
                data = response.json()
                self._available_models = [m.get('name') for m in data.get('models', [])]
            else:
                self._available_models = []
        except Exception:
            self._available_models = []
        return self._available_models
    
    def generate_text(self, prompt: str) -> Optional[str]:
        """
        Generate text using Ollama model
        
        Args:
            prompt: Input prompt for the model
            
        Returns:
            Generated text or None if error occurs
        """
        try:
            logger.info(f"Generating text with {self.model}...")
            response = requests.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "temperature": 0.7
                },
                timeout=self.timeout
            )
            
            if response.status_code == 200:
                data = response.json()
                text = data.get("response", "").strip()
                logger.info(f"Generated text successfully ({len(text)} chars)")
                return text
            else:
                logger.error(f"Ollama API error: HTTP {response.status_code}")
                return None
                
        except requests.exceptions.Timeout:
            logger.error(f"Generation timed out after {self.timeout}s - model may be slow on first run")
            return None
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Connection error during generation: {e}")
            return None
        except Exception as e:
            logger.error(f"Error generating text with Ollama: {type(e).__name__}: {e}")
            return None
    
    def chat(self, question: str, context_title: Optional[str] = None,
             context_text: Optional[str] = None,
             history: Optional[List[Dict]] = None) -> Optional[str]:
        """Answer a question, optionally grounded in connector-provided context.

        This is the source-agnostic primitive behind the chat UI: the caller
        pulls context from any connector (clipboard, commands, meeting, …) and
        passes it here as plain text. ``history`` is an optional list of
        ``{"role": "user"|"assistant", "content": str}`` for multi-turn chats.
        """
        parts: List[str] = []
        if context_text:
            parts.append(
                "You are a helpful assistant. Use the context below to answer the "
                "user's question. If the answer isn't in the context, say so.\n\n"
                f"Context ({context_title or 'provided context'}):\n{context_text}\n"
            )
        else:
            parts.append("You are a helpful assistant.\n")
        for m in history or []:
            role = "User" if m.get("role") == "user" else "Assistant"
            content = (m.get("content") or "").strip()
            if content:
                parts.append(f"{role}: {content}")
        parts.append(f"User: {question}\nAssistant:")
        return self.generate_text("\n".join(parts))

    def summarize_context(self, context_title: Optional[str],
                          context_text: Optional[str]) -> Optional[str]:
        """Summarise connector-provided context (clipboard, commands, meetings, …).

        The source-agnostic counterpart to ``chat``: the AI Summaries tab pulls
        context from any connector and asks for a concise bullet summary.
        """
        if not context_text:
            return "No context to summarize."
        prompt = (
            f"Summarize the following {context_title or 'content'} in 3-6 concise "
            "bullet points. Identify the main themes and anything notable. "
            "Be brief — bullet points only, no preamble.\n\n"
            f"{context_text}\n\nSummary:"
        )
        return self.generate_text(prompt)

    def summarize_entries(self, entries: List[ClipboardEntry]) -> Optional[str]:
        """
        Create a summary of clipboard entries
        
        Args:
            entries: List of clipboard entries to summarize
            
        Returns:
            Summary text or None if error occurs
        """
        if not entries:
            return "No clipboard entries to summarize."
        
        # Build content summary
        content_summary = "Clipboard entries:\n\n"
        for i, entry in enumerate(entries, 1):
            if entry.content_type == 'text':
                preview = entry.text_content[:200] if entry.text_content else ""
                if len(entry.text_content or "") > 200:
                    preview += "..."
                content_summary += f"{i}. [TEXT] {preview}\n"
            else:
                content_summary += f"{i}. [IMAGE] {entry.image_path}\n"
        
        prompt = f"""Analyze these clipboard entries and give a concise summary (3-5 bullet points). Identify what the user was working on.
Be brief — use short bullet points, not paragraphs.

{content_summary}

Summary:"""
        
        return self.generate_text(prompt)
    
    def analyze_daily_activity(self, entries: List[ClipboardEntry]) -> Optional[str]:
        """
        Analyze daily clipboard activity pattern
        
        Args:
            entries: List of clipboard entries for the day
            
        Returns:
            Analysis text or None if error occurs
        """
        if not entries:
            return "No activity recorded for this day."
        
        # Count by type
        text_count = sum(1 for e in entries if e.content_type == 'text')
        image_count = sum(1 for e in entries if e.content_type == 'image')
        total_size = sum(e.content_size for e in entries)
        
        # Get sample content
        text_samples = []
        for entry in entries[:10]:
            if entry.content_type == 'text' and entry.text_content:
                preview = entry.text_content[:100]
                if len(entry.text_content) > 100:
                    preview += "..."
                text_samples.append(preview)
        
        prompt = f"""Analyze this day of clipboard activity. Give a short summary in 3-5 bullet points covering: what the user likely worked on, any patterns, and key observations.
Be brief — bullet points only, under 100 words total.

Day stats:
- Entries: {len(entries)} ({text_count} text, {image_count} images)
- Size: {total_size / 1024:.1f} KB

Sample content:
{chr(10).join(['- ' + s for s in text_samples])}

Insights:"""
        
        return self.generate_text(prompt)
    
    def analyze_weekly_activity(self, entries: List[ClipboardEntry]) -> Optional[str]:
        """
        Analyze weekly clipboard activity pattern
        
        Args:
            entries: List of clipboard entries for the week
            
        Returns:
            Analysis text or None if error occurs
        """
        if not entries:
            return "No activity recorded for this week."
        
        # Group by date
        by_date = {}
        for entry in entries:
            date = entry.timestamp.date() if entry.timestamp else None
            if date:
                if date not in by_date:
                    by_date[date] = []
                by_date[date].append(entry)
        
        # Summary statistics
        text_count = sum(1 for e in entries if e.content_type == 'text')
        image_count = sum(1 for e in entries if e.content_type == 'image')
        total_size = sum(e.content_size for e in entries)
        
        # Get common topics (from text entries)
        text_samples = []
        for entry in entries[:20]:
            if entry.content_type == 'text' and entry.text_content:
                preview = entry.text_content[:80]
                if len(entry.text_content) > 80:
                    preview += "..."
                text_samples.append(preview)
        
        prompt = f"""Analyze this week of clipboard activity. Give 3-5 bullet points covering: main themes/projects, busy days, work patterns.
Be brief — bullet points only, under 120 words total.

Week stats:
- Active days: {len(by_date)}
- Entries: {len(entries)} ({text_count} text, {image_count} images)
- Size: {total_size / 1024:.1f} KB

Sample content:
{chr(10).join(['- ' + s for s in text_samples])}

Weekly insights:"""
        
        return self.generate_text(prompt)
    
    def explain_content(self, content: str, content_type: str = 'text') -> Optional[str]:
        """
        Explain what a clipboard entry means
        
        Args:
            content: The content to explain
            content_type: 'text' or 'image'
            
        Returns:
            Explanation text or None if error occurs
        """
        if not content:
            return "No content to explain."
        
        prompt = f"""Briefly explain what this clipboard content is and what it might be used for. 1-2 sentences max.

Content ({content_type}):
{content[:500]}

Explanation:"""
        
        return self.generate_text(prompt)
    
    def explain_content(self, content: str, content_type: str = 'text') -> Optional[str]:
        """
        Explain what a clipboard entry means
        
        Args:
            content: The content to explain
            content_type: 'text' or 'image'
            
        Returns:
            Explanation or None if error occurs
        """
        if not content:
            return None
        
        if len(content) > 500:
            content = content[:500] + "..."
        
        prompt = f"""Briefly explain what this {content_type} content means and what it might be used for:

{content}

Explanation:"""
        
        return self.generate_text(prompt)


def get_daily_summary(db: Database, date_str: str, ollama_url: str = "http://localhost:11434",
                      model: str = "ministral-3:3b") -> Dict:
    """
    Get daily summary including AI analysis
    
    Args:
        db: Database instance
        date_str: Date in YYYY-MM-DD format
        ollama_url: Ollama API URL
        model: Model name to use for analysis
        
    Returns:
        Dictionary with date, entry count, and AI summary
    """
    entries = db.get_entries_for_date(date_str)
    
    result = {
        'date': date_str,
        'entry_count': len(entries),
        'text_entries': sum(1 for e in entries if e.content_type == 'text'),
        'image_entries': sum(1 for e in entries if e.content_type == 'image'),
        'total_size_kb': sum(e.content_size for e in entries) / 1024,
        'ai_summary': None,
        'ollama_available': False
    }
    
    # Try to get AI summary
    analyzer = OllamaAnalyzer(ollama_url, model)
    if analyzer.is_available():
        result['ollama_available'] = True
        summary = analyzer.analyze_daily_activity(entries)
        result['ai_summary'] = summary
    
    return result


def get_weekly_summary(db: Database, end_date_str: str, days: int = 7, 
                       ollama_url: str = "http://localhost:11434",
                       model: str = "ministral-3:3b") -> Dict:
    """
    Get weekly summary including AI analysis
    
    Args:
        db: Database instance
        end_date_str: End date in YYYY-MM-DD format
        days: Number of days to include (default 7)
        ollama_url: Ollama API URL
        
    Returns:
        Dictionary with date range, entry count, and AI summary
    """
    end_date = datetime.strptime(end_date_str, '%Y-%m-%d')
    start_date = end_date - timedelta(days=days)
    
    # Get all entries in range
    all_entries = []
    for i in range(days + 1):
        current_date = start_date + timedelta(days=i)
        date_str = current_date.strftime('%Y-%m-%d')
        entries = db.get_entries_for_date(date_str)
        all_entries.extend(entries)
    
    result = {
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date_str,
        'entry_count': len(all_entries),
        'text_entries': sum(1 for e in all_entries if e.content_type == 'text'),
        'image_entries': sum(1 for e in all_entries if e.content_type == 'image'),
        'total_size_kb': sum(e.content_size for e in all_entries) / 1024,
        'ai_summary': None,
        'ollama_available': False
    }
    
    # Try to get AI summary
    analyzer = OllamaAnalyzer(ollama_url, model)
    if analyzer.is_available():
        result['ollama_available'] = True
        summary = analyzer.analyze_weekly_activity(all_entries)
        result['ai_summary'] = summary
    
    return result
