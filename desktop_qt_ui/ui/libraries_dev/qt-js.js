// QJSEngine provides Object.entries but lacks Object.fromEntries.
if (!Object.fromEntries) {
  Object.fromEntries = (entries) => {
    const result = {};
    for (const [key, value] of entries) {
      Object.defineProperty(result, key, { value, enumerable: true, configurable: true, writable: true });
    }
    return result;
  };
}
