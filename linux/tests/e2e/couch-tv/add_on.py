# A made up add-on for the container test, with a script, programs it needs and its own staging
import add_ons


class CouchTv(add_ons.AddOn):
    key, name, parts = "couch-tv", "Couch TV", ("couch-tv",)

    def register(self, core):
        spec = core.Spec("user-files", files=(("couch-tv.sh", ".local/bin/couch-tv.sh", 0o755),))
        core.add_part(core.Component("couch-tv", "Couch TV", "Test part", "System", spec, needs=("org.example.Browser", "org.example.Mapper")))


ADD_ON = CouchTv()
