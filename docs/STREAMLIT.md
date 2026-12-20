# Streamlit version

`streamlit_app.py` is a Streamlit front end for the pricing and validation side of the project. It compiles and runs the same C++ `price`
program as the website (price and convergence, Greeks check with standard errors and a Black-Scholes comparison, spot sensitivity, scenarios).

It does **not** include the live engine: UDP multicast feeds, the lock-free queue, the shared-memory publisher and the monitoring dashboard are
separate processes that Streamlit's hosting cannot run. Use the main website (see DEPLOYMENT.md) for those.

## Run locally (Ubuntu or WSL)

```bash
pip install -r requirements.txt        # or: pip install --break-system-packages -r requirements.txt
streamlit run streamlit_app.py
```
Needs `g++` and `cmake`. The first start compiles the pricer into `build/` (a few seconds to a minute).

## Deploy on Streamlit Community Cloud

1. Push the repository to GitHub (it must be reachable by your Streamlit account).
2. Go to share.streamlit.io, sign in with GitHub, choose **Create app**, pick this repository and branch `main`, and set the main file to `streamlit_app.py`.
3. Deploy. `packages.txt` makes the host install `build-essential` and `cmake`; `requirements.txt` installs Streamlit. The first start compiles the pricer.

Not deployed from the environment that produced this repository: it was tested locally with Streamlit's test runner and a browser, not on Streamlit's hosting.
Hosted apps may go to sleep when idle and wake on the next visit. Free hosting has limited memory and CPU, so the app caps paths at 200,000,
tree steps at 5,000, threads at 2, and runs at most two jobs at once for all visitors; a job over 150 seconds is stopped.
