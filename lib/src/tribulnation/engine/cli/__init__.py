"""Engine command tree, registered as `tn engine` and installed as `engine`."""

import typer

from .analysis import check, graph, schema
from .dev import dev_app
from .init import init
from .start import start
from .stop import stop
from .gateway import gateway
from .manager import manager
from .register import register
from .service import service_app
from .sim import sim
from .stack import stack_app
from .task import task_app
from .worker import worker

app = typer.Typer()


@app.callback()
def main():
  """Trading engine: run the gateway and task manager, and control tasks."""


app.command()(init)
app.command()(start)
app.command()(stop)
app.command()(gateway)
app.command()(manager)
app.command()(register)
app.command()(sim)
app.command()(check)
app.command()(graph)
app.command()(schema)
app.command(hidden=True)(worker)
app.add_typer(service_app, name='service')
app.add_typer(task_app, name='task')
app.add_typer(stack_app, name='stack')
app.add_typer(dev_app, name='dev')
