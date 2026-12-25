package io.github.lukaszliniewicz.pandary.domain

/**
 * Every place there is, as one tree: the ones made on this phone, and the ones that came from
 * the server because they were made on the web or on another phone. Parents come before their
 * children, siblings are in the order of their names, and a place whose parent this phone does
 * not have stands at the top.
 */
internal fun placeTree(
    locations: List<LocationNode>,
    nodes: List<SyncedCatalogueNode>,
    nodeKindsByKey: Map<String, NodeKindDefinition> = emptyMap(),
): List<LocationNode> {
    val own = locations.mapTo(HashSet(), LocationNode::id)
    val synced = nodes.filter { it.id !in own }
        .mapNotNull(SyncedCatalogueNode::toCaptureDestinationLocation)
        .map { it.copy(kindIcon = nodeKindsByKey[it.canonicalKindKey]?.icon) }
    val byId = (locations + synced).associateByTo(LinkedHashMap(), LocationNode::id)
    val children = byId.values.groupBy { place -> place.parentId?.takeIf(byId::containsKey) }
    val tree = LinkedHashMap<String, LocationNode>()

    fun add(place: LocationNode, depth: Int) {
        if (place.id in tree) return
        tree[place.id] = place.copy(depth = depth)
        children[place.id].orEmpty().sortedWith(SIBLINGS).forEach { add(it, depth + 1) }
    }

    children[null].orEmpty().sortedWith(SIBLINGS).forEach { add(it, 0) }
    // Two places inside each other have no top. Showing them beats losing them.
    byId.values.forEach { add(it, 0) }
    return tree.values.toList()
}

private val SIBLINGS =
    compareBy<LocationNode> { it.name.lowercase() }.thenBy { it.createdAt }.thenBy { it.id }
