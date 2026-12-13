import org.jetbrains.kotlin.gradle.dsl.JvmTarget

// 多语言基础模块：纯 JVM Kotlin（AppLocale + 生成的 CoreStrings），TV 与手机共用
plugins {
    id("org.jetbrains.kotlin.jvm")
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
}

dependencies {
    api(shared.kotlinx.coroutines.core)
    testImplementation(shared.junit)
}
