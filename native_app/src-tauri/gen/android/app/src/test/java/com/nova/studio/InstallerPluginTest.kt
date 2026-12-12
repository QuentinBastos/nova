package com.nova.studio

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files

class InstallerPluginTest {
  @get:Rule val tmp = TemporaryFolder()

  @Test
  fun apkDuCacheAccepte() {
    val cache = tmp.newFolder("cache")
    assertTrue(InstallerPlugin.isInside(File(cache, "nova-studio.apk"), cache))
    assertTrue(InstallerPlugin.isInside(File(cache, "update/nova-studio.apk"), cache))
  }

  @Test
  fun horsDuCacheRefuse() {
    val cache = tmp.newFolder("cache")
    tmp.newFolder("cache2")
    assertFalse(InstallerPlugin.isInside(cache, cache))
    assertFalse(InstallerPlugin.isInside(File(cache, "../autre.apk"), cache))
    assertFalse(InstallerPlugin.isInside(File(cache, "../cache2/nova-studio.apk"), cache))
    assertFalse(InstallerPlugin.isInside(File(tmp.root, "nova-studio.apk"), cache))
  }

  @Test
  fun lienVersLExterieurRefuse() {
    val cache = tmp.newFolder("cache")
    val outside = tmp.newFile("autre.apk")
    val link = File(cache, "nova-studio.apk")
    Files.createSymbolicLink(link.toPath(), outside.toPath())
    assertFalse(InstallerPlugin.isInside(link, cache))
  }
}
