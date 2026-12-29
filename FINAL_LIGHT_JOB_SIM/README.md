# Moving head simulator

Install the [root requirements](../requirements.txt), then run `.venv/bin/python FINAL_LIGHT_JOB_SIM/server.py` from the repository root. Open [the simulator](http://127.0.0.1:8003) and select **Preview lights** for a silent browser demo.

**Play** loads a local `show_keyframes.json` and its audio through the shared player on macOS. The simulated controller captures DMX channel values for the 3D scene. **Stop** ends playback and clears the fixture channels.

The browser uses a local copy of [Three.js and OrbitControls](static/vendor/THREE-LICENSE.txt).
