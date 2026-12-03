// Server side MathJax: TeX -> standalone SVG string. Bundled into
// server/mathjax.js and run inside the Python plugin through mini-racer.
import "./polyfill.js";

import { liteAdaptor } from "mathjax-full/js/adaptors/liteAdaptor.js";
import { RegisterHTMLHandler } from "mathjax-full/js/handlers/html.js";
import { TeX } from "mathjax-full/js/input/tex.js";
import { AllPackages } from "mathjax-full/js/input/tex/AllPackages.js";
import { mathjax } from "mathjax-full/js/mathjax.js";
import { SVG } from "mathjax-full/js/output/svg.js";

const adaptor = liteAdaptor();
RegisterHTMLHandler(adaptor);

// autoload/require load extensions at runtime, which is impossible here
const packages = AllPackages.filter(p => !["autoload", "require"].includes(p));

const doc = mathjax.document("", {
  InputJax: new TeX({ packages }),
  OutputJax: new SVG({ fontCache: "local" }),
});

globalThis.renderTeX = (tex, display) =>
  adaptor.innerHTML(doc.convert(tex, { display: !!display, em: 16, ex: 8 }));
