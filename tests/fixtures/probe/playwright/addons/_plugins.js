const { skipUnlessAddonEnabled } = require("../addon-gating");

async function skipUnlessOptional() { skipUnlessAddonEnabled("optional"); }

function gatePlugin() {
  return skipUnlessOptional();
}

module.exports = { gatePlugin };
