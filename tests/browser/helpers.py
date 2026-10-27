"""Shared browser actions; assertions remain in the journeys."""


def login(page, role="owner"):
    page.goto("/login")
    page.locator("#email").fill(f"{role}@example.test")
    page.locator("#password").fill("SyntheticPass123!")
    page.locator("#submitBtn").click()
    page.wait_for_url("**/home/")


def assert_pointer_focus_without_outline_flash(page, selector):
    """Sample real animated pointer focus; do not disable/finish transitions."""
    control = page.locator(selector)
    control.scroll_into_view_if_needed()
    control.evaluate("el => el.blur()")
    box = control.bounding_box()
    assert box is not None
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    # Preserve the original hover transition, then isolate the click/focus effect.
    control.evaluate("""async el => {
        await Promise.all(el.getAnimations().filter(a =>
            a.effect.getTiming().iterations !== Infinity).map(a => a.finished));
        await new Promise(requestAnimationFrame);
    }""")
    background = control.evaluate('el => getComputedStyle(el).backgroundColor')
    is_button = control.evaluate("el => el.tagName === 'BUTTON'")
    page.mouse.down()
    try:
        frames = control.evaluate("""async el => {
            const frames = [];
            for (let n = 0; n < 10; n++) {
                const style = getComputedStyle(el);
                frames.push({outline: style.outline, color: style.outlineColor,
                             width: style.outlineWidth, kind: style.outlineStyle,
                             background: style.backgroundColor});
                await new Promise(requestAnimationFrame);
            }
            return frames;
        }""")
        assert control.evaluate("el => el.matches(':focus')"), selector
        for frame in frames:
            if is_button:
                assert frame['background'] == background, (selector, 'Click changed button color', frame)
            transparent = frame['color'] == 'transparent' or (
                frame['color'].startswith('rgba(') and
                float(frame['color'].rstrip(')').split(',')[-1]) == 0
            )
            assert transparent or frame['kind'] == 'none' or float(frame['width'].rstrip('px')) == 0, (selector, frame)
    finally:
        # Release off the control: inspect a real press without submitting/navigating.
        page.mouse.move(0, 0)
        page.mouse.up()


def assert_keyboard_focus_ring(page, selector):
    control = page.locator(selector)
    page.keyboard.press('Tab')
    control.focus()
    control.evaluate("""async el => {
        await Promise.all(el.getAnimations().filter(a =>
            a.effect.getTiming().iterations !== Infinity).map(a => a.finished));
        await new Promise(requestAnimationFrame);
    }""")
    state = control.evaluate("""el => {
        const style = getComputedStyle(el);
        return {visible: el.matches(':focus-visible'),
                ring: style.getPropertyValue('--tw-ring-shadow'), shadow: style.boxShadow};
    }""")
    assert state['visible'], (selector, state)
    assert state['ring'].strip() and state['shadow'] != 'none', (selector, state)


def navigate_without_button_color_flash(page, selector, question):
    """Sample an actual AJAX navigation, including the frame after the response."""
    control = page.locator(selector)
    control.hover()
    control.evaluate("""async el => {
        await Promise.all(el.getAnimations().filter(a =>
            a.effect.getTiming().iterations !== Infinity).map(a => a.finished));
        await new Promise(requestAnimationFrame);
    }""")
    page.evaluate("""selector => {
        const button = document.querySelector(selector);
        window.__navigationCheck = {button, background: getComputedStyle(button).backgroundColor,
                                    frames: [], running: true};
        const sample = () => {
            const check = window.__navigationCheck;
            if (!check?.running) return;
            const current = document.querySelector(selector);
            if (current) check.frames.push({sameButton: current === button,
                hovered: current.matches(':hover'),
                background: getComputedStyle(current).backgroundColor});
            requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
    }""", selector)
    try:
        control.click()
        page.wait_for_function("question => document.querySelector('#current-question')?.value === question",
                               arg=str(question))
        control.evaluate("""async el => {
        await Promise.all(el.getAnimations().filter(a =>
            a.effect.getTiming().iterations !== Infinity).map(a => a.finished));
        await new Promise(requestAnimationFrame);
    }""")
        result = page.evaluate("""() => ({background: window.__navigationCheck.background,
                                         frames: window.__navigationCheck.frames})""")
        assert result['frames'], 'No navigation frames captured'
        for frame in result['frames']:
            assert frame['sameButton'], 'Question navigation replaced its button'
            if frame['hovered']:
                assert frame['background'] == result['background'], (selector, frame)
    finally:
        page.evaluate("window.__navigationCheck.running = false")
