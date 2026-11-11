"""
title: 沟通确认（精简版）
author: Haervwe; reviewed local adaptation
version: 1.0.0
license: MIT
required_open_webui_version: 0.12.5
"""
# Derived from Haervwe/open-webui-tools tools/user_input_tool_set.py
# Upstream commit: c1fac21ad8d0f25db8d1dd1b60733d3daf250744
# Copyright and license: see bundled THIRD_PARTY_LICENSE.txt.
import json
import logging
from typing import Optional, Any, Callable, Awaitable, List
logger = logging.getLogger(__name__)


def _get_owui_panel_styles() -> str:
    return """
        background-color: #171717;
        border: 1px solid #333;
        border-radius: 24px;
        box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.5);
        color: #ececec;
        font-family: Inter, ui-sans-serif, system-ui, sans-serif;
    """

def _get_owui_button_styles(primary: bool = False) -> str:
    if primary:
        # High-contrast Off-white background, black text
        return """
            background-color: #e5e5e5;
            color: #000000;
            border: none;
            padding: 12px 28px;
            border-radius: 9999px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            transition: opacity 0.2s;
        """
    # Dark gray background, white text
    return """
        background-color: #262626;
        color: #ffffff;
        border: 1px solid #404040;
        padding: 12px 28px;
        border-radius: 9999px;
        font-size: 14px;
        font-weight: 500;
        cursor: pointer;
        transition: all 0.2s;
    """

def build_ask_user_js(prompt_text: str, placeholder: str = "Type your response...") -> str:
    prompt_json = json.dumps(prompt_text)
    placeholder_json = json.dumps(placeholder)
    panel_css = _get_owui_panel_styles().replace("\n", " ")
    btn_p = _get_owui_button_styles(True).replace("\n", " ")
    btn_s = _get_owui_button_styles(False).replace("\n", " ")
    
    return f"""
return (function() {{
  return new Promise((resolve) => {{
    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;z-index:999999;background:rgba(0,0,0,0.6);display:flex;align-items:center;justify-content:center;padding:20px;backdrop-filter:blur(2px);';
    
    const panel = document.createElement('div');
    panel.style.cssText = '{panel_css} width:100%;max-width:540px;padding:32px;display:flex;flex-direction:column;gap:24px;';
    
    const titleEl = document.createElement('div');
    titleEl.textContent = {prompt_json};
    titleEl.style.cssText = 'font-size:20px;font-weight:600;color:#fff;line-height:1.3;';
    panel.appendChild(titleEl);

    const input = document.createElement('textarea');
    input.placeholder = {placeholder_json};
    input.style.cssText = 'background:#111;border:1px solid #333;border-radius:12px;padding:16px;color:#fff;font-size:15px;min-height:100px;resize:none;outline:none;font-family:inherit;width:100%;box-sizing:border-box;';
    input.onfocus = () => input.style.borderColor = '#555';
    input.onblur = () => input.style.borderColor = '#333';
    panel.appendChild(input);

    const footer = document.createElement('div');
    footer.style.cssText = 'display:flex;gap:16px;justify-content:stretch;';
    
    const cancelBtn = document.createElement('button');
    cancelBtn.textContent = 'Cancel';
    cancelBtn.style.cssText = '{btn_s} flex:1;';
    cancelBtn.onmouseenter = () => cancelBtn.style.backgroundColor = '#333';
    cancelBtn.onmouseleave = () => cancelBtn.style.backgroundColor = '#262626';
    cancelBtn.onclick = () => {{ cleanup(); resolve(null); }};
    
    const submitBtn = document.createElement('button');
    submitBtn.textContent = 'Confirm';
    submitBtn.style.cssText = '{btn_p} flex:1;';
    submitBtn.onmouseenter = () => submitBtn.style.opacity = '0.9';
    submitBtn.onmouseleave = () => submitBtn.style.opacity = '1';
    submitBtn.onclick = () => {{
      const val = input.value.trim();
      if(val) {{ cleanup(); resolve(val); }}
    }};
    
    footer.appendChild(cancelBtn);
    footer.appendChild(submitBtn);
    panel.appendChild(footer);

    overlay.appendChild(panel);
    document.body.appendChild(overlay);
    input.focus();

    function cleanup() {{
        if(overlay.parentNode) overlay.parentNode.removeChild(overlay);
    }}
    
    overlay.onclick = (e) => {{ if(e.target === overlay) {{ cleanup(); resolve(null); }} }};
    input.onkeydown = (e) => {{
        if((e.ctrlKey || e.metaKey) && e.key === 'Enter') submitBtn.click();
        if(e.key === 'Escape') cancelBtn.click();
    }};
  }});
}})()
    """

def build_give_options_js(prompt_text: str, choices: List[str], context: str = "") -> str:
    prompt_json = json.dumps(prompt_text)
    context_json = json.dumps(context)
    choices_json = json.dumps(choices)
    panel_css = _get_owui_panel_styles().replace("\n", " ")
    btn_s = _get_owui_button_styles(False).replace("\n", " ")
    btn_p = _get_owui_button_styles(True).replace("\n", " ")
    
    return f"""
return (function() {{
  return new Promise((resolve) => {{
    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;z-index:999999;background:rgba(0,0,0,0.6);display:flex;align-items:center;justify-content:center;padding:20px;backdrop-filter:blur(2px);';
    
    const panel = document.createElement('div');
    panel.style.cssText = '{panel_css} width:100%;max-width:500px;padding:32px;display:flex;flex-direction:column;gap:24px;';
    
    const header = document.createElement('div');
    const titleEl = document.createElement('div');
    titleEl.textContent = {prompt_json};
    titleEl.style.cssText = 'font-size:20px;font-weight:600;color:#fff;margin-bottom:8px;';
    header.appendChild(titleEl);
    
    const ctx = {context_json};
    if(ctx) {{
        const ctxEl = document.createElement('div');
        ctxEl.textContent = ctx;
        ctxEl.style.cssText = 'font-size:15px;color:#a3a3a3;line-height:1.4;';
        header.appendChild(ctxEl);
    }}
    panel.appendChild(header);

    const btnGrid = document.createElement('div');
    btnGrid.style.cssText = 'display:flex;flex-direction:column;gap:12px;';
    
    const CHOICES = {choices_json};
    CHOICES.forEach((c) => {{
      const b = document.createElement('button');
      b.textContent = c;
      b.style.cssText = '{btn_p} text-align:center; padding:14px;';
      b.onmouseenter = () => {{ b.style.opacity = '0.9'; }};
      b.onmouseleave = () => {{ b.style.opacity = '1'; }};
      b.onclick = () => {{ cleanup(); resolve(c); }};
      btnGrid.appendChild(b);
    }});
    panel.appendChild(btnGrid);

    const cancelBtn = document.createElement('button');
    cancelBtn.textContent = 'Cancel';
    cancelBtn.style.cssText = '{btn_s} width:100%;';
    cancelBtn.onclick = () => {{ cleanup(); resolve(null); }};
    panel.appendChild(cancelBtn);

    overlay.appendChild(panel);
    document.body.appendChild(overlay);

    function cleanup() {{
        if(overlay.parentNode) overlay.parentNode.removeChild(overlay);
    }}
    overlay.onclick = (e) => {{ if(e.target === overlay) {{ cleanup(); resolve(null); }} }};
  }});
}})()
    """

def _event_call_error(result: Any) -> Optional[str]:
    """OWUI 0.11+ __event_call__ returns {"error": ...} on disconnect/timeout."""
    if isinstance(result, dict) and result.get("error") and not any(
        result.get(k) for k in ("result", "value", "data")
    ):
        return str(result["error"])
    return None

class Tools:

    def __init__(self):
        pass

    async def ask_user_input(self, prompt_text: str, placeholder: str='Type your response...', __event_call__: Optional[Callable[[Any], Awaitable[Any]]]=None, __event_emitter__: Optional[Callable[[Any], Awaitable[None]]]=None) -> str:
        """
        Ask the user for text input using an ultra-rounded Open WebUI styled modal.
        """
        if not __event_call__:
            return 'Error: Browser interaction not available.'
        if __event_emitter__:
            await __event_emitter__({'type': 'status', 'data': {'description': 'Awaiting response...', 'done': False}})
        try:
            js = build_ask_user_js(prompt_text, placeholder)
            result = await __event_call__({'type': 'execute', 'data': {'code': js}})
            call_error = _event_call_error(result)
            if call_error:
                if __event_emitter__:
                    await __event_emitter__({'type': 'status', 'data': {'description': f'Interaction failed: {call_error}', 'done': True}})
                return f'Error: {call_error}'
            selected = result if isinstance(result, str) else result.get('result') or result.get('value') or result.get('data') if result else None
            if __event_emitter__:
                await __event_emitter__({'type': 'status', 'data': {'description': 'Received' if selected else 'Cancelled', 'done': True}})
            return f'{selected}' if selected else 'User cancelled the prompt.'
        except Exception as e:
            logger.error(f'ask_user_input failed: {e}')
            return f'Error: {e}'

    async def give_options(self, prompt_text: str, choices: List[str], context: str='', __event_call__: Optional[Callable[[Any], Awaitable[Any]]]=None, __event_emitter__: Optional[Callable[[Any], Awaitable[None]]]=None) -> str:
        """
        Show clickable options in an ultra-rounded Open WebUI styled modal.
        """
        if not __event_call__:
            return 'Error: Browser interaction not available.'
        if __event_emitter__:
            await __event_emitter__({'type': 'status', 'data': {'description': 'Awaiting selection...', 'done': False}})
        try:
            js = build_give_options_js(prompt_text, choices, context)
            result = await __event_call__({'type': 'execute', 'data': {'code': js}})
            call_error = _event_call_error(result)
            if call_error:
                if __event_emitter__:
                    await __event_emitter__({'type': 'status', 'data': {'description': f'Interaction failed: {call_error}', 'done': True}})
                return f'Error: {call_error}'
            selected = result if isinstance(result, str) else result.get('result') or result.get('value') or result.get('data') if result else None
            if __event_emitter__:
                await __event_emitter__({'type': 'status', 'data': {'description': 'Selected' if selected else 'Cancelled', 'done': True}})
            return f'{selected}' if selected else 'User cancelled the selection.'
        except Exception as e:
            logger.error(f'give_options failed: {e}')
            return f'Error: {e}'

# MIT License
# 
# Copyright (c) 2024 Juan Jose Soliz Priore
# 
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
# 
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
# 
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
