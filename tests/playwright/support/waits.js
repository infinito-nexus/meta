const { test } = require('@playwright/test');

const withinTest = () => test.info().timeout * 0.75;

module.exports = { withinTest };
