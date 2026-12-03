# mathjaxRender

Renders TeX formulas in challenge descriptions **on the server**. CTFd does not run scripts
from challenge descriptions, so MathJax can't run in the browser there.

```markdown
Inline: $a_1 * b_2$ or \(\{x \mid x > 0\}\)

Display: $$\sum_{i=1}^{n} i = \frac{n(n+1)}{2}$$ or \[ ... \] or \begin{equation} ... \end{equation}
```

Markdown and HTML formatting work around the formulas as usual. These are left as text:

- code spans and code blocks
- prices like `$5 and $10`: inline `$…$` needs no space inside the delimiters and no digit
  after the closing `$`
- escaped `\$`

## Settings

`Admin → Plugins → MathJax Render` (`/admin/mathjaxrender`): one toggle that turns rendering on
or off. It's on by default.

## How it works

1. A hook on the challenge view (`LuaUtils.run_after_route` on `api.challenges_challenge`,
   like LLMObfuscate) first runs a cheap regex on the description. Descriptions without math
   are left untouched.
2. The formulas are taken from the **raw** description and replaced by placeholders. Then core's
   `build_markdown` runs, and the rendered formulas replace the placeholders. Rendering the
   already compiled HTML would not work, because markdown corrupts TeX: `a_1 * b_2` turns into
   emphasis, and `\(` / `\{` lose their backslash.
3. The description in the view is replaced with the result. Changes that plugins hooked in
   earlier made to the description are carried over. For example, LLMObfuscate's hidden span is
   kept. If it would end up inside a formula, it's moved to just after it.

### Rendering

- MathJax 3 (`mathjax-full` from npm) is bundled by `npx yarn build` into `server/mathjax.js`.
- It runs in V8 through `mini-racer`, installed from `requirements.txt` when the Docker image
  is built.
- mini-racer deadlocks in gevent monkey-patched processes, and the CTFd gunicorn workers are
  such processes. So V8 runs in a helper process (`renderer.py`), one per worker, that talks to
  the plugin over pipes. It's started on first use and restarted if it dies or takes longer than
  10 s.
- Rendered formulas are cached (2048 entries per worker).

### Output

Each formula is an SVG used as a CSS mask over a `currentColor` background, in a
`<mjx-render>` element.

- The formula takes the text colour, so it works in dark mode.
- As an image, it can't run scripts or follow links, whatever the TeX contains (`\href`,
  `\class`, …). The TeX source is only kept as escaped text in `aria-label`.
- It's a custom element instead of a `<span>`, so regexes that look for the end of the
  description span (`LuaUtils.insert_in_element`) keep working.
- The downside: a formula has a single colour (`\color` has no effect), and links in formulas
  don't work.

## Build

```sh
npx yarn install
npx yarn build                     # config page JS + server/mathjax.js
docker-compose up -d --build ctfd  # after changing requirements.txt
```
