// ArchUnit sketch. Replace example and its package names before adoption.
import com.tngtech.archunit.core.importer.ClassFileImporter;
import org.junit.jupiter.api.Test;
import static com.tngtech.archunit.lang.syntax.ArchRuleDefinition.noClasses;

class CoreBoundaryTest {
    @Test void coreUsesNoHostAdapters() {
        noClasses().that().resideInAPackage("..core..")
            .should().dependOnClassesThat().resideInAnyPackage(
                "..adapters..", "java.io..", "java.net..", "java.nio.file..",
                "kotlin.io..", "java.util.concurrent..")
            .check(new ClassFileImporter().importPackages("example"));
    }
}
