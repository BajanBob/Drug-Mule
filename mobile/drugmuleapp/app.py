"""DrugMule for Android: runs the same verified engine on the phone and shows
it in a web view. Uses the lite database, downloaded once and then used
offline until the next weekly update."""
import toga
from toga.style import Pack

from drugmule import server


class DrugMuleApp(toga.App):
    def startup(self):
        data = self.paths.data
        data.mkdir(parents=True, exist_ok=True)
        url, self.engine = server.start_background(data / "drugmule.db", port=0,
                                                   edition="lite")
        self.main_window = toga.MainWindow(title=self.formal_name)
        self.main_window.content = toga.WebView(url=url, style=Pack(flex=1))
        self.main_window.show()


def main():
    return DrugMuleApp()
