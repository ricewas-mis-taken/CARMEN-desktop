from mac_os import installed_apps_mac


def test_apples_own_apps_folder_is_scanned():
    assert "/System/Applications" in installed_apps_mac.APP_DIRS
