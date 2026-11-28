"""Run the Compose app and advertise the published URL in the startup log."""

from copy import deepcopy
from logging import Filter, LogRecord

import uvicorn
from uvicorn.config import LOGGING_CONFIG


class LocalStartupURL(Filter):
    def filter(self, record: LogRecord) -> bool:
        if record.name == "uvicorn.error" and str(record.msg).startswith("Uvicorn running on "):
            message = record.getMessage()
            if "http://0.0.0.0:" in message:
                record.msg = message.replace("http://0.0.0.0:", "http://localhost:", 1)
                record.args = ()
                record.__dict__.pop("color_message", None)
        return True


if __name__ == "__main__":
    log_config = deepcopy(LOGGING_CONFIG)
    log_config["filters"] = {"local_startup_url": {"()": LocalStartupURL}}
    log_config["handlers"]["default"]["filters"] = ["local_startup_url"]
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8001, proxy_headers=True, log_config=log_config)
