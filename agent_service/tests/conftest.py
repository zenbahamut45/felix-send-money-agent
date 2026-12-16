import os

# Unit tests never reach Agent Engine, whatever the environment says.
os.environ["SESSION_SERVICE_URI"] = "memory://"
