"""The sign-in with a typed-in code that Microsoft and HeadlessMC share."""

import asyncio

from agent.codesignin import CodeSignIn


class SignIn(CodeSignIn):
    code_wait = 0.05
    no_answer = "No code came."
    problems = (ValueError,)

    def __init__(self, wait_for_owner):
        super().__init__()
        self._wait_for_owner = lambda answered: wait_for_owner(self, answered)

    def status(self):
        return {"pending": self.pending}


async def test_the_code_stays_on_screen_until_the_owner_typed_it_in():
    typed = asyncio.Event()

    async def ask(sign_in, answered):
        sign_in.pending = {"code": "ABCD"}
        answered()
        await typed.wait()
        sign_in.pending = None

    sign_in = SignIn(ask)
    assert (await sign_in.sign_in())["pending"] == {"code": "ABCD"}
    waiting = sign_in._task
    await sign_in.sign_in()  # a second click keeps the same code
    assert sign_in._task is waiting
    typed.set()
    await waiting
    assert sign_in.pending is None


async def test_every_way_a_sign_in_fails_says_why():
    async def refused(sign_in, answered):
        raise ValueError("Microsoft said no.")

    async def silent(sign_in, answered):
        await asyncio.sleep(10)

    async def gave_up(sign_in, answered):
        sign_in.pending = {"code": "ABCD"}

    assert (await SignIn(refused).sign_in())["pending"] == {"error": "Microsoft said no."}
    assert (await SignIn(silent).sign_in())["pending"] == {"error": "No code came."}
    stopped = (await SignIn(gave_up).sign_in())["pending"]["error"]
    assert stopped.startswith("The sign-in stopped before it finished")
