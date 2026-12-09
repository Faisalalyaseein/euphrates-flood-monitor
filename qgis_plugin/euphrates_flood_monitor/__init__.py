def classFactory(iface):
    from .plugin import EuphratesFloodPlugin
    return EuphratesFloodPlugin(iface)
