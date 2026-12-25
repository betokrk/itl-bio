#!/bin/sh
cd /home/ethos/.assistant/workspace/work/itl-bio
rm -f qa/local.db*
ITL_DB=/home/ethos/.assistant/workspace/work/itl-bio/qa/local.db exec python3 -c "
import seed, seed_demo, app
seed.seed_all(force=True); seed_demo.seed_demo_data(force=True)
a=app.create_app(); a.run(host='127.0.0.1', port=8111, debug=False)
"
