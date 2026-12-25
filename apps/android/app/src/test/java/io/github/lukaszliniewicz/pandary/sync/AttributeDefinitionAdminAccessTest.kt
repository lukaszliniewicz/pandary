package io.github.lukaszliniewicz.pandary.sync

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AttributeDefinitionAdminAccessTest {
    @Test
    fun onlyOwnerAndAdminRolesCanStartPropertyAdministration() {
        assertTrue("owner".isPropertyAdministrator())
        assertTrue("admin".isPropertyAdministrator())
        assertFalse("member".isPropertyAdministrator())
        assertFalse("unexpected".isPropertyAdministrator())
    }
}
