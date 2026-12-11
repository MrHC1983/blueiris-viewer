# Changelog

## 0.1.3

- Run proxied UI3 in an opaque-origin iframe and enforce the sandbox in response CSP, including direct document access.
- Replace cookie-authorized frame requests with a separate short-lived read-only capability. Preserve strict same-origin authenticated bootstrap and HttpOnly SameSite=Strict renewal cookies.
- Support credential-free Origin:null JSON/media requests and narrowly scoped CORS preflight; revoke capabilities with their Home Assistant session.
- Keep UI3 preference/cookie compatibility in frame memory, with no Home Assistant storage or token bridge.
- Add HTTP authorization and real-browser adversarial regressions to CI.
- Add testing documentation, correct public installation guidance, and include documentation in manual-install archives.
