# Chat Input UI Component - Key Press Handling Research

## Summary
The chat input component is a standard NiceGUI `ui.input()` element that uses keyboard event binding to handle user input. Currently, it sends messages only on Enter key press, with no support for Shift+Enter or other modifiers for multi-line input.

## File Locations

### Primary Implementation
- **File**: `/Users/cyyang/GitHub/newsletter-assistant/services/frontend/src/frontend/page.py`
- **Component Creation**: Lines 220-226 (chat input and send button)
- **Event Binding**: Line 361 (Enter key handler)
- **Handler Function**: Lines 354-359 (send_chat)

### Supporting JavaScript
- **File**: `/Users/cyyang/GitHub/newsletter-assistant/services/frontend/src/frontend/livekit_widget.py`
- **Function**: `lkSendChat()` (Lines 302-311) - Sends message to LiveKit room

## Current Implementation Details

### Chat Input Element (page.py, lines 220-226)
```python
with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
    chat_input = (
        ui.input(placeholder="Connect to start chatting")
        .classes("flex-1")
        .props("outlined dense disable")
    )
    chat_send_btn = ui.button(icon="send").props("flat round dense disable")
```

**Properties**:
- `placeholder="Connect to start chatting"` - Changes to `"Type a message…"` when connected
- Single-line input (no multiline support currently)
- Uses Quasar `outlined` and `dense` props for styling
- Initially disabled until LiveKit connects

### Send Chat Handler (page.py, lines 354-359)
```python
async def send_chat() -> None:
    text = chat_input.value.strip()
    if not text:
        return
    chat_input.set_value("")
    await ui.run_javascript(f"lkSendChat({json.dumps(text)})", timeout=5.0)
```

**Behavior**:
1. Gets the input value and strips whitespace
2. Returns early if empty
3. Clears the input field
4. Sends message via JavaScript `lkSendChat()` to LiveKit

### Enter Key Binding (page.py, line 361)
```python
chat_input.on("keydown.enter.prevent", send_chat)
```

**Binding Details**:
- **Event**: `keydown.enter.prevent` (NiceGUI event syntax)
- **Effect**: Prevents default browser behavior with `.prevent`
- **Handler**: Calls `send_chat()` async function
- **Modifiers**: No modifier support - plain Enter only

For comparison, the search input uses the same pattern (line 349):
```python
search_input.on("keydown.enter.prevent", run_search)
```

### JavaScript Send Function (livekit_widget.py, lines 302-311)
```javascript
async function lkSendChat(text) {
  if (!_room || _room.state !== 'connected') return;
  await _room.localParticipant.sendText(text, { topic: 'lk.chat' });
  // Route through segment Map so typed messages wait behind any
  // non-final assistant segments, preserving chronological order.
  const syntheticId = 'CHAT_' + Date.now();
  _segments.set(syntheticId, { role: 'user', text, final: true, emitted: false });
  _flushSegments();
}
```

**Details**:
- Validates room connection before sending
- Sends text to LiveKit via `localParticipant.sendText()`
- Creates synthetic segment to preserve transcript ordering
- Routes through segment map so typed messages wait for assistant segments

## NiceGUI Event Syntax

The framework uses Quasar/Vue event syntax:
- `keydown.enter.prevent` - Triggers on Enter key, prevents default
- `keydown.enter` - Would trigger without preventing default
- `keydown.shift.enter` - Would trigger on Shift+Enter (possible syntax)
- `keydown.ctrl.enter` - Would trigger on Ctrl+Enter (possible syntax)

## Connection State Management

The input is enabled/disabled based on LiveKit connection status:

**Connected (page.py, lines 665-671)**:
```python
chat_input.props(remove="disable")
chat_input.props('placeholder="Type a message…"')
chat_send_btn.props(remove="disable")
```

**Disconnected (page.py, lines 673-678)**:
```python
chat_input.props(add="disable")
chat_input.props('placeholder="Connect to start chatting"')
chat_send_btn.props(add="disable")
```

## Potential Enhancement Points

1. **Multiline Support**: Currently single-line only. To support multiline:
   - Change from `ui.input()` to `ui.textarea()` or add custom `style` with `rows` prop
   - Update Enter/Shift+Enter bindings appropriately

2. **Keyboard Modifiers**: Could add new event bindings:
   - `keydown.shift.enter.prevent` - For new line in multiline mode
   - `keydown.ctrl.enter.prevent` - Alternative send shortcut
   - `keydown.meta.enter.prevent` - Mac Cmd+Enter support

3. **Accessibility**: 
   - Chat send button accessible via keyboard (Tab navigation)
   - No explicit ARIA labels on chat input (could be added)

## Related Components

- **Quick Reply Chips** (lines 229-235, 365-370): Buttons for preset messages
- **Search Input** (lines 164-173, 349-350): Similar Enter key binding pattern
- **Notes Select** (lines 239-248): Dropdown for viewing past sessions

## Key Takeaway

The chat input currently uses `keydown.enter.prevent` binding to trigger message sending with no modifier key support. To enable Shift+Enter for multiline input while keeping Enter as send, you would need to:

1. Create separate event handlers for `keydown.enter.prevent` (send) and `keydown.shift.enter` (newline)
2. Update the input element to support multiline (textarea or input with multiline styling)
3. Modify the Python handler to distinguish between regular Enter and modifier+Enter combinations
