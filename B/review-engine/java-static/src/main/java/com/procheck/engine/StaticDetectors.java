package com.procheck.engine;

import java.util.List;

public final class StaticDetectors {
    private StaticDetectors() {}

    public static List<Review.Detector> all() {
        return List.of(new JavaRules.Mvc(), new MapperDetector(), new JavaRules.EmptyCatch(),
                new JavaRules.UtilBoundary(), new PomDetector(), new JarDetector(),
                new HandbookJavaRules.ControlBracesDetector(), new HandbookJavaRules.BigDecimalConstructorDetector(),
                new HandbookJavaRules.ExecutorsFactoryDetector(), new HandbookJavaRules.FinallyReturnDetector(),
                new JavaDeclarationRules.EnumNames(), new JavaDeclarationRules.LongSuffix(),
                new JavaDateRules.CurrentMillis(), new JavaDateRules.JdbcDateTypes(), new JavaDeclarationRules.PackageCase(),
                new MavenDependencyRules.FamilyVersions(), new MavenDependencyRules.DeclarationPlacement(),
                new MavenReactorVersions(), new MavenLibraryVersion(), new JavaApiEnumReturn(),
                new JavaExpressionRules.CastSpacing(), new JavaExpressionRules.ParameterSpacing(),
                new JavaExpressionRules.NestedAssignment(),
                new JavaMemberRules.StaticOwner(), new JavaMemberRules.OverrideAnnotation(),
                new JavaValueRules.WeekYearPattern(), new JavaValueRules.EmptyCollection(),
                new JavaLayoutRules.ControlKeywordSpacing(), new JavaLayoutRules.LineCommentSpacing(),
                new JavaLayoutRules.MethodLength(),
                new JavaBraceLayout(), new JavaLineWrapping(),
                new JavaIndentation(),
                new JavaPunctuationRules.ParenthesesAndBlocks(), new JavaPunctuationRules.OperatorSpacing(),
                new JavaIdentifierRules.ForbiddenEnds(), new JavaIdentifierRules.HanNames(),
                new JavaIdentifierRules.LowerCamel(),
                new ErrorCodeShape(),
                new JavaMethodOrder.OverloadGrouping(), new JavaMethodOrder.ReadingOrder(),
                new MysqlDdlRules.IdentifierShape(), new MysqlDdlRules.IndexNaming(), new MysqlDdlRules.VarcharLength(),
                new JavaLoggingRules.LoggingBackend(), new JavaLoggingRules.DirectConsole(),
                new JavaTestRules.SourceDirectory(),
                new JavaTestAutomation(),
                new MysqlDdlRules.ReservedNames(), new MysqlDdlRules.ForeignKeys(),
                new JavaLogMessages.Parameterized(), new JavaLogMessages.ExceptionContext(),
                new JavaArrayDeclarations(), new JavaDocumentationRules.DeclarationComment(),
                new JavaDocumentationRules.MethodCommentPosition(),
                new JavaApiRules.BoxedIntegralComparison(), new JavaApiRules.SubListArrayCast(),
                new JavaApiRules.RepeatedRegexCompilation(), new JavaDeprecatedApi(), new JavaCollectionDiamond(),
                new MysqlSelectProjection(), new MapperResultMapping(), new JavaSwitchBranches(), new BlobTextFormat(),
                new JavaStringAccumulation(), new JavaMapIteration());
    }
}
